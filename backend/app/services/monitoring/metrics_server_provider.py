"""Current CPU and memory from metrics.k8s.io."""


def get_metrics(custom, plural, namespace=None):
    try:
        params = {'group': 'metrics.k8s.io', 'version': 'v1beta1', 'plural': plural, '_request_timeout': 8}
        data = custom.list_namespaced_custom_object(namespace=namespace, **params) if namespace else custom.list_cluster_custom_object(**params)
        items = data['items']
        if not isinstance(items, list):
            return [], False
        return items, True
    except Exception:
        return [], False


def metric_maps(items, is_node=False):
    result = {}
    for item in items:
        try:
            meta = item['metadata']
            key = meta['name'] if is_node else (meta['namespace'], meta['name'])
            result[key] = item
        except (KeyError, TypeError):
            continue
    return result
