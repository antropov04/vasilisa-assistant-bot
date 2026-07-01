from scheduler.jobs import schedule_task_reminder


def run_post_actions(result, bot, scheduler) -> None:
    """Исполняет побочные эффекты из DispatchResult в транспортном слое."""
    for act in result.post_actions:
        if act.get("type") == "schedule_reminder" and scheduler is not None and bot is not None:
            schedule_task_reminder(scheduler, bot, act["task"])
