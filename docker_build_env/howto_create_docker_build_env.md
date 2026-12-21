# Docker Build Environment

The Docker build environment is defined by [Dockerfile](Dockerfile) and [entrypoint.sh](entrypoint.sh). These two files are the source of truth for the runner image, dependencies, registration, and startup behavior.

Build the image from this directory:

```bash
docker build -t gha-runner-ubuntu:24.04 .
```

Run the resulting image with the environment variables required by `entrypoint.sh`:

```bash
docker run -d \
  --name my-local-runner \
  --privileged \
  --restart unless-stopped \
  -e REPO_URL="https://github.com/<OWNER>/<REPO>" \
  -e RUNNER_TOKEN="<RUNNER_REGISTRATION_TOKEN>" \
  -e RUNNER_NAME="local-docker-runner" \
  gha-runner-ubuntu:24.04
```

Check startup and runner status with:

```bash
docker logs -f my-local-runner
```
