"""DeepInfra container API wrappers.

Thin helpers over ``sky.adaptors.deepinfra.rest_request`` that map the four
documented endpoints (POST/GET/DELETE on ``/v1/containers``) into the
``Dict``-shaped representations expected by ``sky.provision.deepinfra.instance``.
"""

import textwrap
from typing import Any, Dict, List, Optional

from sky import sky_logging
from sky.adaptors import deepinfra

logger = sky_logging.init_logger(__name__)

# Default base image documented at https://docs.deepinfra.com/gpu-instances.
DEFAULT_IMAGE = 'di-cont-ubuntu-torch:latest'
# Default Linux user inside the DeepInfra container; SSH is reachable as
# ``ssh ubuntu@<container-ip>`` per the docs.
SSH_USER = 'ubuntu'


def _cloud_init_user_data(public_key: str) -> str:
    """Returns a cloud-config user_data blob.

    Responsibilities:

    1. ``bootcmd`` installs ``rsync`` and the tools SkyPilot's setup needs
       during cloud-init's INIT stage. INIT completes before the CONFIG
       stage's ``users`` module registers the SSH key, so by the time
       SkyPilot can SSH in, rsync is on PATH. The DeepInfra base image
       (``di-cont-ubuntu-torch``) ships without rsync.
    2. ``users`` adds ``ubuntu``'s authorized key. ``sudo`` is granted
       without a password to match SkyPilot's assumptions on other Linux
       clouds.
    3. ``write_files`` drops a hardened sshd snippet (password auth off,
       root login off, agent forwarding off).
    4. ``runcmd`` installs an iptables ruleset that drops all inbound
       traffic except SSH. DeepInfra exposes the container on a public IP
       with no provider-managed firewall, and SkyPilot's Ray processes
       bind to ``0.0.0.0`` — without these rules the Ray dashboard,
       gRPC, and Redis ports would be reachable from the open internet.
       Inter-cluster comms go over SSH (DeepInfra is single-node anyway),
       so port 22 is the only inbound opening we need.
    """
    return textwrap.dedent(f"""\
        #cloud-config
        bootcmd:
          - DEBIAN_FRONTEND=noninteractive apt-get update -y || true
          - DEBIAN_FRONTEND=noninteractive apt-get install -y rsync curl patch ca-certificates iptables || true
        users:
          - name: {SSH_USER}
            shell: /bin/bash
            sudo: 'ALL=(ALL) NOPASSWD:ALL'
            ssh_authorized_keys:
              - {public_key}
        write_files:
          - path: /etc/ssh/sshd_config.d/99-skypilot-deepinfra.conf
            permissions: '0644'
            content: |
              PasswordAuthentication no
              PermitRootLogin no
              MaxAuthTries 3
              LoginGraceTime 30
              X11Forwarding no
              AllowAgentForwarding no
        runcmd:
          - |
            if command -v iptables >/dev/null && iptables -L INPUT >/dev/null 2>&1; then
              iptables -F INPUT
              iptables -A INPUT -i lo -j ACCEPT
              iptables -A INPUT -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
              iptables -A INPUT -p tcp --dport 22 -j ACCEPT
              iptables -P INPUT DROP
              echo "skypilot-deepinfra: iptables hardening applied"
            else
              echo "skypilot-deepinfra: iptables unavailable in this container; firewall NOT applied" >&2
            fi
          - kill -HUP "$(pidof sshd)" || service ssh reload || true
        """)


def list_instances() -> Dict[str, Dict[str, Any]]:
    """Lists all containers visible to the configured API key.

    Returns:
        ``{container_id: {status, name, external_ip, ssh_port, ...}}``.
        ``external_ip`` and ``ssh_port`` may be missing while the container
        is still in ``creating`` / ``starting``.
    """
    resp = deepinfra.rest_request('GET', '/containers')
    # The API may return either a bare list or a wrapped ``{"containers": [...]}``
    # envelope depending on version; handle both.
    if isinstance(resp, dict):
        containers = resp.get('containers', resp.get('data', []))
    else:
        containers = resp or []

    result: Dict[str, Dict[str, Any]] = {}
    for container in containers:
        info = _normalize(container)
        if info is not None:
            result[info['id']] = info
    return result


def get_instance(container_id: str) -> Optional[Dict[str, Any]]:
    """Fetches a single container by ID."""
    try:
        resp = deepinfra.rest_request('GET', f'/containers/{container_id}')
    except RuntimeError as e:
        if '404' in str(e):
            return None
        raise
    container = resp.get('container', resp) if isinstance(resp, dict) else None
    return _normalize(container) if container else None


def launch(
    cluster_name: str,
    node_type: str,
    instance_type: str,
    image_name: Optional[str],
    public_key: str,
) -> str:
    """Creates a DeepInfra container and returns its container_id.

    ``instance_type`` is forwarded as-is to ``gpu_config`` (e.g.
    ``'1xB200-180GB'``); the catalog uses the same string for both purposes.
    """
    name = f'{cluster_name}-{node_type}'
    body = {
        'name': name,
        'gpu_config': instance_type,
        'container_image': image_name or DEFAULT_IMAGE,
        'cloud_init_user_data': _cloud_init_user_data(public_key),
    }
    resp = deepinfra.rest_request('POST', '/containers', json=body)
    container_id = _extract_id(resp)
    if container_id is None:
        # The container was likely created but we can't track it; surface the
        # raw response so the operator can clean it up by hand.
        raise RuntimeError(
            f'DeepInfra container creation returned no id: {resp!r}')
    return container_id


def remove(container_id: str) -> None:
    """Terminates the given container."""
    deepinfra.rest_request('DELETE', f'/containers/{container_id}')


def get_ssh_ports(cluster_name: str) -> List[int]:
    """Returns SSH ports for all instances in the cluster (one per node)."""
    instances = list_instances()
    possible_names = [f'{cluster_name}-head', f'{cluster_name}-worker']
    ports: List[int] = []
    for instance in instances.values():
        if instance.get('name') in possible_names and instance.get('ssh_port'):
            ports.append(instance['ssh_port'])
    assert ports, f'No instances found for cluster {cluster_name}.'
    return ports


def _extract_id(resp: Any) -> Optional[str]:
    """Pulls the container id out of a POST response.

    DeepInfra returns ``{"container_id": "container-..."}`` on success; some
    other shapes (``id`` at the top level, ``container.id`` nested) are
    tolerated to stay robust against undocumented schema drift.
    """
    if resp is None:
        return None
    if isinstance(resp, dict):
        for key in ('container_id', 'id'):
            if key in resp and resp[key]:
                return str(resp[key])
        container = resp.get('container')
        if isinstance(container, dict):
            for key in ('id', 'container_id'):
                if key in container and container[key]:
                    return str(container[key])
    return None


def _normalize(container: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Normalizes a DeepInfra container record into the shape we use.

    The OpenAPI spec at https://api.deepinfra.com/openapi.json defines
    ``ContainerRentalOut`` with fields ``id`` / ``name`` / ``state`` /
    ``ip`` / ``fail_reason`` (plus timestamps and pricing). SSH always
    lands on port 22. We tolerate alternate field names for ``id``/``ip``
    in case the schema drifts.
    """
    if not container:
        return None
    container_id = container.get('id') or container.get('container_id')
    if container_id is None:
        return None

    state = (container.get('state') or container.get('status') or
             '').lower() or 'unknown'

    external_ip = (container.get('ip') or container.get('public_ip') or
                   container.get('external_ip'))

    return {
        'id': str(container_id),
        'name': container.get('name'),
        'status': state,
        'external_ip': external_ip,
        'internal_ip': external_ip,
        'ssh_port': 22 if external_ip else None,
        'fail_reason': container.get('fail_reason'),
        'vcpu_count': container.get('vcpu_count') or container.get('vcpus'),
    }
