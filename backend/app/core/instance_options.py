CPU_OPTIONS_MILLICORES = (250, 500, 1000,2000) 
MEMORY_OPTIONS_MIB = (256, 512, 1024,2048)
STORAGE_OPTIONS_GIB = (1, 5, 10,20)


def resource_bounds(settings):
    return {
        'cpu_millicores': (min(CPU_OPTIONS_MILLICORES), settings.instance_max_cpu_millicores),
        'memory_mib': (min(MEMORY_OPTIONS_MIB), settings.instance_max_memory_mib),
        'storage_gib': (min(STORAGE_OPTIONS_GIB), settings.instance_max_storage_gib),
    }
