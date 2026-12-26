import asyncio
import io
import logging
import math
import os
import re
import tempfile
import threading
import time
import warnings
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple, Union

from aiohttp import ClientError
from dotenv import load_dotenv
from flask import Flask, Response, jsonify, request
from inference_sdk import InferenceHTTPClient
from inference_sdk.http.client import HTTPClientError
from PIL import Image, UnidentifiedImageError


BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")
LOGGER = logging.getLogger("roboflow_server")
if not LOGGER.handlers:
    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    )
    LOGGER.addHandler(stream_handler)
LOGGER.setLevel(logging.INFO)
_LOGGED_MAPPINGS: Set[Tuple[str, str]] = set()
_LOGGED_DISCREPANCIES: Set[str] = set()

MODEL_ID = os.getenv(
    "ROBOFLOW_MODEL_ID",
    "computer-parts-zbh2e-ftho1/2",
)
API_URL = os.getenv("ROBOFLOW_API_URL", "https://serverless.roboflow.com")
MAX_IMAGE_BYTES = 4 * 1024 * 1024
MAX_IMAGE_PIXELS = 25_000_000
MAX_REQUEST_BYTES = MAX_IMAGE_BYTES + 64 * 1024
INFERENCE_TIMEOUT_SECONDS = 15
ALLOWED_ORIGINS = {
    origin.strip()
    for origin in os.getenv(
        "SCANNER_ALLOWED_ORIGINS",
        "https://mohamadsaadon.github.io",
    ).split(",")
    if origin.strip()
}
IMAGE_SUFFIXES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}
IMAGE_FORMATS = {
    "JPEG": "image/jpeg",
    "PNG": "image/png",
    "WEBP": "image/webp",
}
DETECTION_RATE_LIMIT_PER_SECOND = 12
DETECTION_RATE_LIMIT_BURST = 30

_ALIASES = {
    "cpu": "CPU",
    "processor": "CPU",
    "central processing unit": "CPU",
    "gpu": "GPU",
    "graphics card": "GPU",
    "graphics processing unit": "GPU",
    "video card": "GPU",
    "hdd": "HDD",
    "hard disk": "HDD",
    "hard drive": "HDD",
    "ram": "RAM",
    "memory": "RAM",
    "random access memory": "RAM",
    "ssd": "SSD",
    "solid state drive": "SSD",
    "storage": "Storage",
    "storage device": "Storage",
    "motherboard": "Motherboard",
    "mainboard": "Motherboard",
    "mobo": "Motherboard",
    "rom": "ROM",
    "bios": "ROM",
    "keyboard": "Keyboard",
    "computer keyboard": "Keyboard",
    "mouse": "Mouse",
    "computer mouse": "Mouse",
}


def _normalized_label(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", label.casefold()).strip()


def resolve_component_key(label: str) -> Optional[str]:
    return _ALIASES.get(_normalized_label(label))


def _optional_number(
    prediction: Dict[str, Any],
    field: str,
    warnings: List[str],
    class_name: str,
) -> Optional[float]:
    value = prediction.get(field)
    if value is None:
        warnings.append(f"{class_name}: missing {field}")
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        warnings.append(f"{class_name}: invalid {field}")
        return None
    if not math.isfinite(number):
        warnings.append(f"{class_name}: non-finite {field}")
        return None
    if field == "confidence" and not 0 <= number <= 1:
        warnings.append(f"{class_name}: out-of-range confidence")
        return None
    return number


def _normalize_predictions(
    raw_predictions: List[Any],
) -> Tuple[List[Dict[str, Any]], List[str], List[str]]:
    predictions: List[Dict[str, Any]] = []
    unmapped_classes: List[str] = []
    warnings: List[str] = []

    for index, raw in enumerate(raw_predictions):
        if not isinstance(raw, dict):
            warnings.append(f"prediction {index}: expected an object")
            continue

        class_name = raw.get("class")
        if not isinstance(class_name, str) or not class_name.strip():
            warnings.append(f"prediction {index}: missing class name")
            continue
        class_name = class_name.strip()
        component_key = resolve_component_key(class_name)
        if component_key is None:
            if class_name not in unmapped_classes:
                unmapped_classes.append(class_name)
            warnings.append(f"unmapped model class: {class_name}")
        elif class_name.casefold() != component_key.casefold():
            mapping = (class_name, component_key)
            if mapping not in _LOGGED_MAPPINGS:
                LOGGER.info(
                    "Mapped Roboflow class %r to application component %r",
                    class_name,
                    component_key,
                )
                _LOGGED_MAPPINGS.add(mapping)

        confidence = _optional_number(raw, "confidence", warnings, class_name)
        predictions.append(
            {
                "className": class_name,
                "componentKey": component_key,
                "confidence": confidence,
                "x": _optional_number(raw, "x", warnings, class_name),
                "y": _optional_number(raw, "y", warnings, class_name),
                "width": _optional_number(raw, "width", warnings, class_name),
                "height": _optional_number(raw, "height", warnings, class_name),
            }
        )

    return predictions, unmapped_classes, warnings


app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = MAX_REQUEST_BYTES
_client: Optional[InferenceHTTPClient] = None
_client_lock = threading.Lock()


class TokenBucket:
    def __init__(self, rate: int, capacity: int) -> None:
        self.rate = rate
        self.capacity = capacity
        self.tokens = float(capacity)
        self.updated_at = time.monotonic()
        self.lock = threading.Lock()

    def consume(self) -> Tuple[bool, int]:
        with self.lock:
            now = time.monotonic()
            self.tokens = min(
                self.capacity,
                self.tokens + (now - self.updated_at) * self.rate,
            )
            self.updated_at = now
            if self.tokens >= 1:
                self.tokens -= 1
                return True, 0
            return False, math.ceil((1 - self.tokens) / self.rate)


# One shared bucket suits students behind the same NAT; Cloud Run is capped at one instance.
_detection_rate_limiter = TokenBucket(
    DETECTION_RATE_LIMIT_PER_SECOND,
    DETECTION_RATE_LIMIT_BURST,
)


def _get_client() -> InferenceHTTPClient:
    global _client
    if _client is None:
        with _client_lock:
            if _client is None:
                api_key = os.getenv("ROBOFLOW_API_KEY")
                if not api_key:
                    raise RuntimeError(
                        "ROBOFLOW_API_KEY is not configured in the server environment."
                    )
                _client = InferenceHTTPClient(api_url=API_URL, api_key=api_key)
    return _client


@app.before_request
def check_origin() -> Optional[Tuple[Response, int]]:
    origin = request.headers.get("Origin")
    if origin and origin not in ALLOWED_ORIGINS:
        return jsonify({"error": "This origin is not allowed."}), 403
    return None


@app.after_request
def add_cors_headers(response: Response) -> Response:
    origin = request.headers.get("Origin")
    if origin and origin in ALLOWED_ORIGINS:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type"
        response.headers["Vary"] = "Origin"
    return response


@app.before_request
def limit_detection_requests() -> Optional[Tuple[Response, int]]:
    if request.path != "/api/detect" or request.method != "POST":
        return None
    allowed, retry_after = _detection_rate_limiter.consume()
    if not allowed:
        response = jsonify({"error": "Too many detection requests. Try again shortly."})
        response.headers["Retry-After"] = str(max(1, retry_after))
        return response, 429
    return None


@app.errorhandler(413)
def image_too_large(_: Exception) -> Tuple[Response, int]:
    LOGGER.warning("Rejected oversized request.")
    return jsonify({"error": "Image exceeds the 4 MB upload limit."}), 413


def _is_valid_image(image_bytes: bytes, mimetype: str) -> bool:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(image_bytes)) as image:
                if IMAGE_FORMATS.get(image.format or "") != mimetype:
                    return False
                if (
                    image.width <= 0
                    or image.height <= 0
                    or image.width * image.height > MAX_IMAGE_PIXELS
                ):
                    return False
                image.verify()
    except (
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        OSError,
        SyntaxError,
        UnidentifiedImageError,
        ValueError,
    ):
        return False
    return True


@app.get("/api/health")
def health() -> Response:
    return jsonify(
        {
            "status": "ok",
            "model_id": MODEL_ID,
            "inference_configured": bool(os.getenv("ROBOFLOW_API_KEY")),
        }
    )


@app.post("/api/detect")
def detect() -> Union[Tuple[Response, int], Response]:
    uploaded = request.files.get("image")
    if uploaded is None:
        return jsonify({"error": "Upload an image using the 'image' field."}), 400

    mimetype = uploaded.mimetype or ""
    suffix = IMAGE_SUFFIXES.get(mimetype)
    if suffix is None:
        return jsonify(
            {"error": "Supported image types are JPEG, PNG, and WebP."}
        ), 415

    image_bytes = uploaded.read(MAX_IMAGE_BYTES + 1)
    if not image_bytes:
        return jsonify({"error": "The uploaded image is empty."}), 400
    if len(image_bytes) > MAX_IMAGE_BYTES:
        return jsonify({"error": "Image exceeds the 4 MB upload limit."}), 413
    if not _is_valid_image(image_bytes, mimetype):
        return jsonify({"error": "The uploaded file is not a valid matching image."}), 400

    try:
        client = _get_client()
    except RuntimeError as error:
        LOGGER.error("%s", error)
        return jsonify({"error": str(error)}), 503

    try:
        with tempfile.TemporaryDirectory() as temporary_directory:
            image_path = Path(temporary_directory) / f"frame{suffix}"
            image_path.write_bytes(image_bytes)
            result = asyncio.run(
                asyncio.wait_for(
                    client.infer_async(str(image_path), model_id=MODEL_ID),
                    timeout=INFERENCE_TIMEOUT_SECONDS,
                )
            )
    except asyncio.TimeoutError:
        LOGGER.warning("Roboflow inference timed out.")
        return jsonify({"error": "Roboflow inference timed out. Try again."}), 504
    except (HTTPClientError, ClientError) as error:
        LOGGER.error(
            "Roboflow inference request failed (%s).",
            type(error).__name__,
        )
        return jsonify({"error": "Roboflow inference failed. Try again later."}), 502
    except OSError as error:
        LOGGER.exception("Could not prepare the image for inference.")
        return jsonify({"error": f"Could not prepare the image: {error}"}), 500

    raw_predictions = result.get("predictions") if isinstance(result, dict) else None
    if not isinstance(raw_predictions, list):
        LOGGER.error(
            "Unexpected Roboflow response for model %s: missing predictions list.",
            MODEL_ID,
        )
        return jsonify(
            {"error": "Roboflow returned an unexpected response format."}
        ), 502

    predictions, unmapped_classes, warnings = _normalize_predictions(
        raw_predictions
    )
    new_warnings = [
        warning for warning in warnings if warning not in _LOGGED_DISCREPANCIES
    ]
    if new_warnings:
        LOGGER.warning(
            "Model result discrepancies for %s: %s",
            MODEL_ID,
            "; ".join(new_warnings),
        )
        _LOGGED_DISCREPANCIES.update(new_warnings)
    LOGGER.info(
        "Model %s returned %d predictions; unmapped classes: %s",
        MODEL_ID,
        len(predictions),
        unmapped_classes or "none",
    )
    return jsonify(
        {
            "model_id": MODEL_ID,
            "predictions": predictions,
            "unmappedClasses": unmapped_classes,
            "warnings": warnings,
        }
    )


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
