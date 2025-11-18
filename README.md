# Music Separation as a Service (MSaaS)

Small microservices project that separates music into stems (vocals, drums, bass, other) using DEMUCS in worker containers. Redis is used as the job queue (job metadata) and MinIO is used for object storage (raw input and separated outputs).

## What this repo contains
- rest/ — REST API service (accepts uploads, writes job metadata to Redis, stores files in MinIO `queue`)
- worker/ — Worker that reads Redis, fetches files from MinIO, runs DEMUCS, uploads to `output`
- minio/ — MinIO Helm values and config
- redis/ — Redis k8s manifests
- k8s/ — example deployments/services/ingress
- sample request scripts (`short-sample-request.py`, `sample-requests.py`)

## Architecture (high level)
User → REST API → (store file) MinIO `queue` + (push job) Redis  
Worker(s) ← Redis job ← download file from MinIO → process with DEMUCS → upload results to MinIO `output`.

## Default credentials & endpoints (used in this project)
- MinIO API: http://localhost:9000 (AccessKey: `rootuser`, Secret: `rootpass123`)
- MinIO Console: http://localhost:9001
- Redis: localhost:6379
- REST API default port: 8080 or 5000 (check rest deployment)

## Prerequisites (local)
- Docker
- kubectl
- Helm
- Minikube (or access to GKE)
- Python 3.9+ (use venv)
- mc (MinIO client) — optional but handy

## Quick local dev (Minikube)
1. Start minikube bash:
   
minikube start --memory=8g --cpus=4

2. Create Namespaces:

kubectl create namespace minio-ns

kubectl create namespace redis-ns

3. Deploy Redis:

kubectl apply -f [redis-deployment.yaml]

kubectl apply -f [redis-service.yaml]

4. Deploy MinIO via Helm :

helm repo add minio https://charts.min.io/

helm repo update

helm install minio-proj minio/minio --namespace minio-ns --values [minio-config.yaml]

5. Port Forward (or use minikube servies)

kubectl port-forward -n redis-ns svc/redis 6379:6379 &

kubectl port-forward -n minio-ns svc/minio-proj 9000:9000 &

kubectl port-forward -n minio-ns svc/minio-proj-console 9001:9001 &

6. Test connections:

redis-cli -h 127.0.0.1 -p 6379 ping    # PONG

mc alias set local http://localhost:9000 rootuser rootpass123

mc ls local       # should list buckets queue/ and output/

## Running Sample Request Once REST API is Deployed:

Use provided script (edit REST env inside file to point to your host):

python3 [short-sample-request.py]

or curl:

curl -X POST -F "file=@/path/to/song.mp3" http://<REST_HOST>/separate

## Build & push Docker images (to GCR):

1. Authenticate & Configure Docker:

gcloud auth login

gcloud auth configure-docker

gcloud config set project <PROJECT_ID>

2. Build and push:

docker build -t gcr.io/<PROJECT_ID>/rest-api:v1 ./rest

docker build -t gcr.io/<PROJECT_ID>/worker:v1 ./worker

docker push gcr.io/<PROJECT_ID>/rest-api:v1

docker push gcr.io/<PROJECT_ID>/worker:v1

3. Deploy to GKE (brief) : Create cluster (example):
- gcloud container clusters create msaas-cluster --zone us-central1-a --num-nodes=3 --machine-type=e2-standard-4 --enable-autoscaling --min-nodes=1 --max-nodes=5
- gcloud container clusters get-credentials msaas-cluster --zone=us-central1-a
- kubectl get nodes

4. Create namespaces and deploy Redis/MinIO as above (use adjusted MinIO values for PVC/persistence). Deploy REST and worker using your k8s manifests (update image to GCR path):
- kubectl apply -f k8s/rest-deployment.yaml
- kubectl apply -f k8s/rest-service.yaml
- kubectl apply -f k8s/worker-deployment.yaml

5. Configure HPA for workers (example):
- kubectl autoscale deployment worker --min=2 --max=10 --cpu-percent=70

## Important notes & troubleshooting:

- MinIO buckets configured in minio/minio-config.yaml (queue, output) — ensure these names match worker/REST code.
- DEMUCS is used inside the worker; it needs large memory (~6+ GB) per job. Size your nodes accordingly.
- If kubectl complains about gke-gcloud-auth-plugin not found, install it:
- Linux: gcloud components install gke-gcloud-auth-plugin or package google-cloud-sdk-gke-gcloud-auth-plugin
- Set env: export USE_GKE_GCLOUD_AUTH_PLUGIN=True
- If port-forward fails with "address already in use", find and kill the process (e.g. pkill -f port-forward or sudo lsof -i :9000).
- Use virtualenv for local Python development:

  python3 -m venv venv
  
  source venv/bin/activate
  
  pip install -r rest/requirements.txt

## How it works in short:

Client uploads MP3 to REST API.

REST stores MP3 in MinIO queue and pushes job metadata to Redis.

Worker BLPOP from Redis, downloads MP3 from MinIO, runs DEMUCS, uploads stems to MinIO output.

User/download client fetches stems from MinIO.

## Useful Commands:

kubectl get pods -A

kubectl logs -l app=worker -n <namespace> --tail 200

mc ls local/output

mc cp local/output/<job-id>/drums.mp3 ./drums.mp3

## License & acknowledgements:

- Worker uses DEMUCS (facebookresearch/demucs) — follow its license.  
- MinIO, Redis, Kubernetes are open source.
