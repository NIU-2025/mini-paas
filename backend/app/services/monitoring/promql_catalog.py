"""Only fixed queries with scoped, validated labels may reach Prometheus."""
import json
import math
import re
from typing import Literal

from app.core.config import settings

TimeRange = Literal['1h', '6h', '24h', '7d']
RANGES = {'1h': (3600, 60), '6h': (21600, 120), '24h': (86400, 300), '7d': (604800, 1800)}
NAME = re.compile(r'[a-z0-9](?:[-a-z0-9.]{0,251}[a-z0-9])?')


def window(time_range):
    if time_range not in RANGES:
        raise ValueError('unsupported time range')
    seconds, step = RANGES[time_range]
    if seconds > settings.prometheus_max_range_days * 86400:
        raise ValueError('time range exceeds retention')
    return seconds, max(step, math.ceil(seconds / (settings.prometheus_max_points - 1)))


def label(name):
    if not name or not NAME.fullmatch(name):
        raise ValueError('invalid resource name')
    return json.dumps(name)


def workload_queries(namespace, *, pod=None, deployments=None):
    scope = f'namespace={label(namespace)},container="workload"'
    if pod is not None:
        scope += f',pod={label(pod)}'
    else:
        # These unique deployment names come from the owner's database records.
        # Include historical ReplicaSets, but never match mp-1 against mp-10.
        if not deployments or any(not re.fullmatch(r'mp-[1-9][0-9]*', d) for d in deployments):
            raise ValueError('no verified deployments')
        scope += ',pod=~"(' + '|'.join(sorted(deployments)) + ')-[a-z0-9]+-[a-z0-9]+"'
    cadvisor = 'job="kubelet",metrics_path="/metrics/cadvisor",' + scope

    def rate(metric, extra=''):
        return f'sum(rate({metric}{{{cadvisor}{extra}}}[5m]))'

    cpu = rate('container_cpu_usage_seconds_total', ',cpu="total"')
    throttled = rate('container_cpu_cfs_throttled_periods_total')
    periods = rate('container_cpu_cfs_periods_total')
    return {
        'cpu': ('m', f'1000 * {cpu}'),
        'memory': ('MiB', f'sum(container_memory_working_set_bytes{{{cadvisor}}}) / 1048576'),
        'throttling': ('%', f'100 * {throttled} / {periods}'),
        'restarts': ('次', f'sum(kube_pod_container_status_restarts_total{{job="kube-state-metrics",{scope}}})'),
    }


def admin_pod_queries(namespace, pod):
    # Sum named application containers only; never accept a raw PromQL expression.
    scope = f'namespace={label(namespace)},pod={label(pod)},container!="",container!="POD",image!=""'
    cadvisor = 'job="kubelet",metrics_path="/metrics/cadvisor",' + scope
    return {
        'cpu': ('m', f'1000 * sum(rate(container_cpu_usage_seconds_total{{{cadvisor},cpu="total"}}[5m]))'),
        'memory': ('MiB', f'sum(container_memory_working_set_bytes{{{cadvisor}}}) / 1048576'),
    }


def node_queries(node=None):
    # Match the exporter at each evaluation time, even if a node changed IP.
    match = '' if node is None else (
        ' and on(instance) node_uname_info{job="node-exporter",nodename=' + label(node) + '}')

    def series(metric, filters='', rate=False):
        value = metric + '{job="node-exporter"' + filters + '}'
        if rate:
            value = f'rate({value}[5m])'
        return f'({value}{match})'

    def used(available, total, filters=''):
        return f'100 * (1 - sum({series(available, filters)}) / sum({series(total, filters)}))'

    def throughput(metric, devices):
        return 'B/s', 'sum(' + series(metric, f',device=~"{devices}"', True) + ')'

    idle = series('node_cpu_seconds_total', ',mode="idle"', True)
    disks = '(sd|vd|xvd)[a-z]+|nvme[0-9]+n[0-9]+'
    interfaces = 'en[a-z0-9]+|eth[0-9]+'
    return {
        'cpu': ('%', f'100 * (1 - avg({idle}))'),
        'memory': ('%', used('node_memory_MemAvailable_bytes', 'node_memory_MemTotal_bytes')),
        'disk': ('%', used('node_filesystem_avail_bytes', 'node_filesystem_size_bytes', ',mountpoint="/"')),
        'read': throughput('node_disk_read_bytes_total', disks),
        'write': throughput('node_disk_written_bytes_total', disks),
        'receive': throughput('node_network_receive_bytes_total', interfaces),
        'transmit': throughput('node_network_transmit_bytes_total', interfaces),
    }


ROOT_DISK = (
    '100 * (1 - node_filesystem_avail_bytes{job="node-exporter",mountpoint="/"} '
    '/ node_filesystem_size_bytes{job="node-exporter",mountpoint="/"}) '
    '* on(instance) group_left(nodename) node_uname_info{job="node-exporter"}'
)
