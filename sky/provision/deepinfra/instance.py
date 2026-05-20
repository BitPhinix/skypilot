"""DeepInfra instance provisioning."""
import time
import traceback
from typing import Any, Dict, List, Optional, Tuple

from sky import sky_logging
from sky.provision import common
from sky.provision.deepinfra import utils
from sky.utils import common_utils
from sky.utils import resources_utils
from sky.utils import status_lib
from sky.utils import ux_utils

POLL_INTERVAL = 5
QUERY_PORTS_TIMEOUT_SECONDS = 60

logger = sky_logging.init_logger(__name__)

# DeepInfra lifecycle states documented at
# https://docs.deepinfra.com/gpu-instances/overview.
_PENDING_STATUSES = {'creating', 'starting'}
_RUNNING_STATUS = 'running'
_TERMINAL_STATUSES = {'shutting_down', 'failed', 'deleted'}

_STATUS_MAP: Dict[str, Optional[status_lib.ClusterStatus]] = {
    'creating': status_lib.ClusterStatus.INIT,
    'starting': status_lib.ClusterStatus.INIT,
    'running': status_lib.ClusterStatus.UP,
    'shutting_down': status_lib.ClusterStatus.STOPPED,
    'failed': status_lib.ClusterStatus.STOPPED,
    'deleted': None,
}


def _filter_instances(cluster_name_on_cloud: str,
                      status_filters: Optional[List[str]],
                      head_only: bool = False) -> Dict[str, Any]:
    instances = utils.list_instances()
    possible_names = [f'{cluster_name_on_cloud}-head']
    if not head_only:
        possible_names.append(f'{cluster_name_on_cloud}-worker')

    filtered: Dict[str, Any] = {}
    for instance_id, instance in instances.items():
        if status_filters is not None and instance['status'] not in status_filters:
            continue
        if instance.get('name') in possible_names:
            filtered[instance_id] = instance
    return filtered


def _get_head_instance_id(instances: Dict[str, Any]) -> Optional[str]:
    for inst_id, inst in instances.items():
        name = inst.get('name') or ''
        if name.endswith('-head'):
            return inst_id
    return None


def run_instances(region: str, cluster_name: str, cluster_name_on_cloud: str,
                  config: common.ProvisionConfig) -> common.ProvisionRecord:
    """Runs instances for the given cluster."""
    del cluster_name  # unused

    # Wait for any pending instances from previous launches to settle so we
    # don't accidentally double-count them.
    while True:
        pending = _filter_instances(cluster_name_on_cloud,
                                    list(_PENDING_STATUSES))
        if not pending:
            break
        logger.info(f'Waiting for {len(pending)} pending DeepInfra '
                    'instances to be ready.')
        time.sleep(POLL_INTERVAL)

    existing = _filter_instances(cluster_name_on_cloud, [_RUNNING_STATUS])
    head_instance_id = _get_head_instance_id(existing)

    to_start_count = config.count - len(existing)
    if to_start_count < 0:
        raise RuntimeError(
            f'Cluster {cluster_name_on_cloud} already has {len(existing)} '
            f'nodes, but {config.count} are required.')

    if to_start_count == 0:
        if head_instance_id is None:
            raise RuntimeError(
                f'Cluster {cluster_name_on_cloud} has no head node.')
        return common.ProvisionRecord(
            provider_name='deepinfra',
            cluster_name=cluster_name_on_cloud,
            region=region,
            zone=None,
            head_instance_id=head_instance_id,
            resumed_instance_ids=[],
            created_instance_ids=[])

    created_instance_ids: List[str] = []
    for _ in range(to_start_count):
        node_type = 'head' if head_instance_id is None else 'worker'
        try:
            instance_id = utils.launch(
                cluster_name=cluster_name_on_cloud,
                node_type=node_type,
                instance_type=config.node_config['InstanceType'],
                image_name=config.node_config.get('ImageId'),
                public_key=config.node_config['PublicKey'],
            )
        except Exception as e:  # pylint: disable=broad-except
            logger.warning(f'DeepInfra run_instances error: {e}\n'
                           f'Full traceback:\n{traceback.format_exc()}')
            raise
        logger.info(f'Launched DeepInfra instance {instance_id}.')
        created_instance_ids.append(instance_id)
        if head_instance_id is None:
            head_instance_id = instance_id

    # Wait until all instances are running and have an external IP / SSH port,
    # OR surface a clear error if any of them transitioned to ``failed``.
    while True:
        all_instances = _filter_instances(cluster_name_on_cloud, None)
        failed = [(i, inst) for i, inst in all_instances.items()
                  if inst['status'] in _TERMINAL_STATUSES]
        if failed:
            reasons = ', '.join(
                f'{i}: {inst.get("fail_reason") or inst["status"]}'
                for i, inst in failed)
            raise RuntimeError(
                f'DeepInfra container(s) failed before becoming ready: '
                f'{reasons}')
        running = {
            i: inst
            for i, inst in all_instances.items()
            if inst['status'] == _RUNNING_STATUS
        }
        ready = sum(
            1 for inst in running.values()
            if inst.get('external_ip') and inst.get('ssh_port') is not None)
        logger.info(f'Waiting for instances to be ready: '
                    f'({ready}/{config.count}).')
        if ready >= config.count:
            break
        time.sleep(POLL_INTERVAL)

    assert head_instance_id is not None, 'head_instance_id should not be None'
    return common.ProvisionRecord(
        provider_name='deepinfra',
        cluster_name=cluster_name_on_cloud,
        region=region,
        zone=None,
        head_instance_id=head_instance_id,
        resumed_instance_ids=[],
        created_instance_ids=created_instance_ids)


def wait_instances(region: str, cluster_name_on_cloud: str,
                   state: Optional[status_lib.ClusterStatus]) -> None:
    del region, cluster_name_on_cloud, state


def stop_instances(
    cluster_name_on_cloud: str,
    provider_config: Optional[Dict[str, Any]] = None,
    worker_only: bool = False,
) -> None:
    raise NotImplementedError(
        'DeepInfra does not support stop; terminate the cluster instead.')


def terminate_instances(
    cluster_name_on_cloud: str,
    provider_config: Optional[Dict[str, Any]] = None,
    worker_only: bool = False,
) -> None:
    """See sky/provision/__init__.py"""
    del provider_config  # unused
    instances = _filter_instances(cluster_name_on_cloud, None)
    for inst_id, inst in instances.items():
        if worker_only and (inst.get('name') or '').endswith('-head'):
            continue
        try:
            utils.remove(inst_id)
        except Exception as e:  # pylint: disable=broad-except
            with ux_utils.print_exception_no_traceback():
                raise RuntimeError(
                    f'Failed to terminate instance {inst_id}: '
                    f'{common_utils.format_exception(e, use_bracket=False)}'
                ) from e


def get_cluster_info(
        region: str,
        cluster_name_on_cloud: str,
        provider_config: Optional[Dict[str, Any]] = None) -> common.ClusterInfo:
    del region  # unused
    running = _filter_instances(cluster_name_on_cloud, [_RUNNING_STATUS])
    instances: Dict[str, List[common.InstanceInfo]] = {}
    head_instance_id = None
    for instance_id, info in running.items():
        instances[instance_id] = [
            common.InstanceInfo(
                instance_id=instance_id,
                internal_ip=info.get('internal_ip') or info.get('external_ip'),
                external_ip=info.get('external_ip'),
                ssh_port=info.get('ssh_port') or 22,
                tags={},
                node_name=instance_id,
            )
        ]
        if (info.get('name') or '').endswith('-head'):
            head_instance_id = instance_id

    custom_ray_options: Optional[Dict[str, Any]] = None
    if head_instance_id is not None:
        head_info = running.get(head_instance_id, {})
        vcpu_count = head_info.get('vcpu_count')
        if vcpu_count is not None:
            # Mirror the RunPod workaround: container-aware vCPU count keeps
            # Ray from spawning one worker per host core.
            custom_ray_options = {'num-cpus': str(int(vcpu_count))}

    return common.ClusterInfo(
        instances=instances,
        head_instance_id=head_instance_id,
        custom_ray_options=custom_ray_options,
        provider_name='deepinfra',
        provider_config=provider_config,
    )


def query_instances(
    cluster_name: str,
    cluster_name_on_cloud: str,
    provider_config: Optional[Dict[str, Any]] = None,
    non_terminated_only: bool = True,
    retry_if_missing: bool = False,
) -> Dict[str, Tuple[Optional['status_lib.ClusterStatus'], Optional[str]]]:
    """See sky/provision/__init__.py"""
    del cluster_name, retry_if_missing  # unused
    assert provider_config is not None, (cluster_name_on_cloud, provider_config)

    instances = _filter_instances(cluster_name_on_cloud, None)
    statuses: Dict[str, Tuple[Optional['status_lib.ClusterStatus'],
                              Optional[str]]] = {}
    for inst_id, inst in instances.items():
        status = _STATUS_MAP.get(inst['status'])
        if non_terminated_only and status is None:
            continue
        # Propagate the DeepInfra fail_reason (e.g. "out of capacity") so the
        # operator sees the real reason behind a STOPPED status.
        reason = inst.get('fail_reason') if inst['status'] == 'failed' else None
        statuses[inst_id] = (status, reason)
    return statuses


def cleanup_ports(
    cluster_name_on_cloud: str,
    ports: List[str],
    provider_config: Optional[Dict[str, Any]] = None,
) -> None:
    del cluster_name_on_cloud, ports, provider_config  # unused


def query_ports(
    cluster_name_on_cloud: str,
    ports: List[str],
    head_ip: Optional[str] = None,
    provider_config: Optional[Dict[str, Any]] = None,
) -> Dict[int, List[common.Endpoint]]:
    """Returns endpoints for the requested ports on the head node.

    DeepInfra exposes the container behind a public IP with SSH on a known
    port; other ports are reachable on the same IP at their declared numbers.
    """
    del provider_config  # unused
    start = time.time()
    requested = resources_utils.port_ranges_to_set(ports)
    while True:
        if head_ip is None:
            instances = _filter_instances(cluster_name_on_cloud,
                                          [_RUNNING_STATUS],
                                          head_only=True)
            if not instances:
                return {}
            head_inst = list(instances.values())[0]
            host = head_inst.get('external_ip')
        else:
            host = head_ip
        if host:
            return {
                port:
                [common.SocketEndpoint(host=str(host), port=int(port))]
                for port in requested
            }
        if time.time() - start > QUERY_PORTS_TIMEOUT_SECONDS:
            logger.warning(
                f'Querying ports {ports} timed out waiting for an IP.')
            return {}
        time.sleep(1)
