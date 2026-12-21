FROM ubuntu:24.04

# Change to "arm64" if running on Apple Silicon / ARM hosts
ARG TARGETARCH="x64"
ARG RUNNER_VERSION="2.338.1"

ENV DEBIAN_FRONTEND=noninteractive \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    RUNNER_ALLOW_RUNASROOT="0"

# Install sudo, standard workflow utilities, and runner dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    sudo \
    ca-certificates \
    curl \
    wget \
    git \
    jq \
    unzip \
    tar \
    gnupg \
    lsb-release \
    build-essential \
    libicu-dev \
    && rm -rf /var/lib/apt/lists/*

# Grant passwordless sudo to the built-in 'ubuntu' user (UID 1000)
RUN usermod -aG sudo ubuntu && \
    echo "ubuntu ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/ubuntu && \
    chmod 0440 /etc/sudoers.d/ubuntu

# Download and extract the GitHub Actions Runner agent
WORKDIR /home/ubuntu/actions-runner
RUN curl -fL -o actions-runner.tar.gz \
    "https://github.com/actions/runner/releases/download/v${RUNNER_VERSION}/actions-runner-linux-${TARGETARCH}-${RUNNER_VERSION}.tar.gz" && \
    tar xzf ./actions-runner.tar.gz && \
    rm -f ./actions-runner.tar.gz && \
    ./bin/installdependencies.sh && \
    rm -rf /var/lib/apt/lists/* && \
    chown -R ubuntu:ubuntu /home/ubuntu/actions-runner

COPY --chown=ubuntu:ubuntu entrypoint.sh /home/ubuntu/entrypoint.sh
RUN chmod +x /home/ubuntu/entrypoint.sh

USER ubuntu
ENTRYPOINT ["/home/ubuntu/entrypoint.sh"]
