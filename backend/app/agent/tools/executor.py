def execute(tool, db, user, arguments):
    """Execute only an enabled, pre-registered readonly handler."""
    if not tool.enabled or tool.internal or tool.risk_level != 'readonly' or tool.requires_approval:
        raise PermissionError('tool is not executable')
    return tool.handler(db, user, arguments)
