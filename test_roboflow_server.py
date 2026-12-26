import asyncio
import os
import unittest
from io import BytesIO
from unittest.mock import patch

import roboflow_server
from PIL import Image


class FakeInferenceClient:
    def __init__(self, result):
        self.result = result
        self.model_id = None
        self.calls = 0

    async def infer_async(self, image_path, model_id):
        with open(image_path, "rb") as image:
            self.image_bytes = image.read()
        self.model_id = model_id
        self.calls += 1
        return self.result


def make_jpeg():
    image = BytesIO()
    Image.new("RGB", (8, 8), color="red").save(image, format="JPEG")
    return image.getvalue()


class RoboflowServerTests(unittest.TestCase):
    def setUp(self):
        self.client = roboflow_server.app.test_client()
        self.original_limiter = roboflow_server._detection_rate_limiter
        roboflow_server._detection_rate_limiter = roboflow_server.TokenBucket(12, 30)

    def tearDown(self):
        roboflow_server._detection_rate_limiter = self.original_limiter

    def post_image(self, image_bytes=None, mimetype="image/jpeg", origin=None):
        headers = {"Origin": origin} if origin else None
        return self.client.post(
            "/api/detect",
            data={
                "image": (
                    BytesIO(image_bytes if image_bytes is not None else make_jpeg()),
                    "frame.jpg",
                    mimetype,
                )
            },
            content_type="multipart/form-data",
            headers=headers,
        )

    def test_detect_returns_every_prediction_and_reports_unmapped_labels(self):
        fake_client = FakeInferenceClient(
            {
                "predictions": [
                    {
                        "class": "CPU",
                        "confidence": 0.94,
                        "x": 100,
                        "y": 90,
                        "width": 60,
                        "height": 50,
                    },
                    {
                        "class": "keyboard",
                        "confidence": 0.87,
                        "x": 220,
                        "y": 180,
                        "width": 130,
                        "height": 70,
                    },
                    {
                        "class": "thermal pad",
                        "confidence": 0.76,
                        "x": 300,
                        "y": 200,
                        "width": 40,
                        "height": 20,
                    },
                ]
            }
        )
        with patch.object(roboflow_server, "_client", fake_client):
            response = self.post_image()

        self.assertEqual(response.status_code, 200)
        result = response.get_json()
        self.assertEqual(len(result["predictions"]), 3)
        self.assertEqual(result["predictions"][0]["componentKey"], "CPU")
        self.assertEqual(result["predictions"][1]["componentKey"], "Keyboard")
        self.assertIsNone(result["predictions"][2]["componentKey"])
        self.assertEqual(result["unmappedClasses"], ["thermal pad"])
        self.assertEqual(fake_client.image_bytes, make_jpeg())
        self.assertEqual(fake_client.model_id, roboflow_server.MODEL_ID)

    def test_missing_api_key_returns_actionable_service_error(self):
        with (
            patch.object(roboflow_server, "_client", None),
            patch.dict(os.environ, {"ROBOFLOW_API_KEY": ""}),
        ):
            response = self.post_image()

        self.assertEqual(response.status_code, 503)
        self.assertIn("ROBOFLOW_API_KEY", response.get_json()["error"])

    def test_health_reports_whether_inference_is_configured(self):
        with patch.dict(os.environ, {"ROBOFLOW_API_KEY": ""}):
            response = self.client.get("/api/health")

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.get_json()["inference_configured"])
        self.assertEqual(
            response.get_json()["model_id"],
            roboflow_server.MODEL_ID,
        )

    def test_bad_confidence_is_reported_without_dropping_detection(self):
        predictions, unmapped, warnings = roboflow_server._normalize_predictions(
            [
                {
                    "class": "graphics card",
                    "confidence": 4,
                    "x": 10,
                    "y": 10,
                    "width": 5,
                    "height": 5,
                }
            ]
        )

        self.assertEqual(predictions[0]["componentKey"], "GPU")
        self.assertIsNone(predictions[0]["confidence"])
        self.assertEqual(unmapped, [])
        self.assertTrue(any("out-of-range confidence" in warning for warning in warnings))

    def test_supported_part_and_peripheral_names_are_mapped(self):
        expected = {
            "cpu": "CPU",
            "GPU": "GPU",
            "HDD": "HDD",
            "RAM": "RAM",
            "SSD": "SSD",
            "keyboard": "Keyboard",
            "mouse": "Mouse",
        }
        for label, component_key in expected.items():
            with self.subTest(label=label):
                self.assertEqual(
                    roboflow_server.resolve_component_key(label),
                    component_key,
                )

    def test_rejects_invalid_image_content_before_inference(self):
        fake_client = FakeInferenceClient({"predictions": []})
        with patch.object(roboflow_server, "_client", fake_client):
            response = self.post_image(b"not an image")

        self.assertEqual(response.status_code, 400)
        self.assertEqual(fake_client.calls, 0)

    def test_rejects_content_type_that_does_not_match_image(self):
        fake_client = FakeInferenceClient({"predictions": []})
        with patch.object(roboflow_server, "_client", fake_client):
            response = self.post_image(make_jpeg(), mimetype="image/png")

        self.assertEqual(response.status_code, 400)
        self.assertEqual(fake_client.calls, 0)

    def test_rejects_images_over_pixel_limit(self):
        fake_client = FakeInferenceClient({"predictions": []})
        with (
            patch.object(roboflow_server, "_client", fake_client),
            patch.object(roboflow_server, "MAX_IMAGE_PIXELS", 32),
        ):
            response = self.post_image()

        self.assertEqual(response.status_code, 400)
        self.assertEqual(fake_client.calls, 0)

    def test_rejects_oversized_image(self):
        response = self.post_image(b"x" * (roboflow_server.MAX_IMAGE_BYTES + 1))

        self.assertEqual(response.status_code, 413)

    def test_rate_limit_allows_thirty_students_to_start_together(self):
        with patch.object(roboflow_server.time, "monotonic", return_value=100.0):
            bucket = roboflow_server.TokenBucket(rate=12, capacity=30)
            self.assertTrue(all(bucket.consume()[0] for _ in range(30)))
            allowed, retry_after = bucket.consume()

        self.assertFalse(allowed)
        self.assertEqual(retry_after, 1)

    def test_limits_detection_burst_without_using_client_ip(self):
        fake_client = FakeInferenceClient({"predictions": []})
        with (
            patch.object(
                roboflow_server,
                "_detection_rate_limiter",
                roboflow_server.TokenBucket(rate=1, capacity=1),
            ),
            patch.object(roboflow_server, "_client", fake_client),
        ):
            first = self.post_image(origin="https://mohamadsaadon.github.io")
            second = self.post_image(origin="https://mohamadsaadon.github.io")

        self.assertEqual(first.status_code, 200)
        self.assertEqual(
            first.headers["Access-Control-Allow-Origin"],
            "https://mohamadsaadon.github.io",
        )
        self.assertEqual(second.status_code, 429)
        self.assertEqual(second.headers["Retry-After"], "1")
        self.assertEqual(fake_client.calls, 1)

    def test_rejects_unapproved_browser_origin(self):
        with patch.object(
            roboflow_server,
            "ALLOWED_ORIGINS",
            {"https://mohamadsaadon.github.io"},
        ):
            response = self.client.get(
                "/api/health",
                headers={"Origin": "https://attacker.example"},
            )

        self.assertEqual(response.status_code, 403)
        self.assertNotIn("Access-Control-Allow-Origin", response.headers)

    def test_inference_timeout_returns_gateway_timeout(self):
        class SlowInferenceClient(FakeInferenceClient):
            async def infer_async(self, image_path, model_id):
                await asyncio.sleep(0.05)
                return await super().infer_async(image_path, model_id)

        with (
            patch.object(roboflow_server, "_client", SlowInferenceClient({})),
            patch.object(roboflow_server, "INFERENCE_TIMEOUT_SECONDS", 0.001),
        ):
            response = self.post_image()

        self.assertEqual(response.status_code, 504)
        self.assertIn("timed out", response.get_json()["error"])


if __name__ == "__main__":
    unittest.main()
