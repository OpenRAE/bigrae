# Disposable synthetic RDP server for native Guacamole transport qualification.
FROM mirror.gcr.io/library/ubuntu@sha256:534baea6a22c03a63003dbc8dbe78fe34bc0d7e595d9a9dc9834884ff530eb55
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    xrdp tigervnc-standalone-server xterm xfonts-base procps iproute2 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --shell /bin/bash synthetic \
    && echo 'synthetic:synthetic-test-only' | chpasswd \
    && printf '#!/bin/sh\nexec xterm\n' > /etc/xrdp/startwm.sh \
    && chmod +x /etc/xrdp/startwm.sh \
    && sed -i 's/^autorun=.*/autorun=Xvnc/' /etc/xrdp/xrdp.ini \
    && mkdir -p /run/xrdp
# xrdp-sesman must run as root to authenticate the synthetic user and start
# the session. See the DS-0002 entry in .trivyignore-config.yaml.
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=3 \
    CMD ["bash", "-c", "exec 3<>/dev/tcp/127.0.0.1/3389"]
CMD ["sh", "-c", "/usr/sbin/xrdp-sesman && exec /usr/sbin/xrdp --nodaemon"]
