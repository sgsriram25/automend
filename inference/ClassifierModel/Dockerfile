# ---------------------------------------------------------------------------
# Standalone CPU image for the classifier API — for running the service on its
# own, outside the full stack.
#
# The build context is classifierModelAPI/, not this directory:
#   docker build -t automend/classifier:dev \
#     -f inference/ClassifierModel/Dockerfile \
#     inference/ClassifierModel/classifierModelAPI
#
# NOTE: this is NOT the image the deployed system uses. infra/docker-compose.yml
# and the Helm chart both run the classifier from infra/dockerfiles/Dockerfile.worker
# so it shares a base layer with the API and the workers. Change that file, not
# this one, if you are altering how the classifier runs in the real stack.
# ---------------------------------------------------------------------------

FROM python:3.12-slim

WORKDIR /app

# Install PyTorch CPU-only first (smaller image, no CUDA libs)
RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
