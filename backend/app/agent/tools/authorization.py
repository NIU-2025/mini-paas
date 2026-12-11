def allowed_for_user(user, tool):
    return user.status == 'active' and bool({role.role_code for role in user.roles} & tool.allowed_roles)
