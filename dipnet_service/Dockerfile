# Build from the repository root:  docker build -f dipnet_service/Dockerfile -t dipnet-service .
# The model weights are never part of the image; mount them read-only at /model.
FROM python:3.7-slim
RUN apt-get update && apt-get install -y --no-install-recommends g++ && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir tensorflow==1.13.1 numpy==1.16.4 protobuf==3.20.3 grpcio==1.62.3 \
    diplomacy==1.1.0 "tornado<6" ujson==1.35 python-hostlist tqdm pyyaml pytz regex requests tabulate \
    toposort "gym==0.12.1" "redis<4" pymysql bs4 html5lib
# settings.py runs 'git rev-parse' on import; only the hash string is needed.
RUN printf '#!/bin/sh\necho unknown\n' > /usr/local/bin/git && chmod +x /usr/local/bin/git
WORKDIR /opt/dipnet
COPY diplomacy_research/models/user_ops/seeded_random.cc ./
# Deliberately no -march=native, so the op runs on CPUs without AVX2/FMA.
RUN python -c "import subprocess, tensorflow as tf; subprocess.check_call(['g++', '-std=c++11', '-shared', '-fPIC', '-O2', 'seeded_random.cc', '-o', 'seeded_random.so'] + tf.sysconfig.get_compile_flags() + tf.sysconfig.get_link_flags())"
COPY diplomacy_research ./diplomacy_research
COPY dipnet_service/service.py ./
ENV HOME=/opt/dipnet/home PYTHONPATH=/opt/dipnet
RUN mkdir home && chown nobody home
USER nobody
# Generate the engine's convoy-path cache now rather than on first start.
RUN python -c "import diplomacy_research.models.state_space"
EXPOSE 8765
CMD ["python", "service.py"]
