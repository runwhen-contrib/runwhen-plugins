from snow_ticket_ops.filtering import default_filter


def main(ctx, event, max_age_days=7, skip_priorities=("1 - Critical",)):
    return {"decision": default_filter(ctx, event, max_age_days, list(skip_priorities))}
