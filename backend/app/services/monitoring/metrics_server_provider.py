"""Current CPU and memory from metrics.k8s.io."""


def get_metrics(custom, plural, namespace=None):
    try:
        params = {'group': 'metrics.k8s.io', 'version': 'v1beta1', 'plural': plural, '_request_timeout': 8}
        items, cursor = [], None
        while True:
            if cursor:
                params['_continue'] = cursor
            data = custom.list_namespaced_custom_object(namespace=namespace, **params) if namespace else custom.list_cluster_custom_object(**params)
            batch = data['items']
            if not isinstance(batch, list):
                return [], False
            items.extend(batch)
            cursor = (data.get('metadata') or {}).get('continue')
            if len(items) > 10000 or (cursor and not batch):
                return [], False
            if not cursor:
                break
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
