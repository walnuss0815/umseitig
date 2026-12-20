"""The pinned orientation model: what the Dockerfile downloads and the code records.

Keep the revision and sha256 in step with the Dockerfile and `.github/workflows/ci.yaml` (a test
checks both).
"""

MODEL_NAME = "tinylens/image-orientation-small"
MODEL_REVISION = "dfe36fa8bc66cd6242cde1fc85baba2053c60763"
MODEL_SHA256 = "df53b42101d5b9eaf9acbfb88b82aed9ea491118c2f81b981571f971ceb0ee3c"
MODEL_URL = (
    f"https://huggingface.co/{MODEL_NAME}/resolve/{MODEL_REVISION}/onnx/model_quantized.onnx"
)
