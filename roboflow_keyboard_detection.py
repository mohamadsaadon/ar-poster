import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from inference_sdk import InferenceHTTPClient


load_dotenv()

# Set this to the project/version shown on the Roboflow model's Deploy page.
ROBOFLOW_MODEL_ID = os.getenv(
    "ROBOFLOW_MODEL_ID",
    "computer-parts-zbh2e-ftho1/2",
)

# Replace this with the path to your keyboard image.
IMAGE_PATH = r"C:\Users\aloumda\Downloads\keyboard.jpg"


def main() -> int:
    api_key = os.getenv("ROBOFLOW_API_KEY")
    if not api_key:
        print(
            "Missing ROBOFLOW_API_KEY. Add it to a .env file or set it as "
            "an environment variable.",
            file=sys.stderr,
        )
        return 1

    image_path = Path(IMAGE_PATH)
    if not image_path.is_file():
        print(f"Image file not found: {image_path}", file=sys.stderr)
        print("Update IMAGE_PATH in roboflow_keyboard_detection.py.", file=sys.stderr)
        return 1

    client = InferenceHTTPClient(
        api_url=os.getenv(
            "ROBOFLOW_API_URL",
            "https://serverless.roboflow.com",
        ),
        api_key=api_key,
    )

    result = client.infer(str(image_path), model_id=ROBOFLOW_MODEL_ID)

    predictions = result.get("predictions", [])
    print(f"Detected {len(predictions)} computer-part prediction(s):")
    for prediction in predictions:
        print(
            f"- {prediction.get('class', 'unknown')}: "
            f"{prediction.get('confidence', 0):.2%}"
        )
        print(
            f"  box=(x={prediction.get('x')}, y={prediction.get('y')}, "
            f"w={prediction.get('width')}, h={prediction.get('height')})"
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
