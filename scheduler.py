from apscheduler.schedulers.background import BackgroundScheduler

from refresh import refresh_cache
import config


def start_scheduler():
    scheduler = BackgroundScheduler()

    for time_str in config.REFRESH_TIMES:
        hour, minute = map(int, time_str.split(":"))
        scheduler.add_job(refresh_cache, "cron", hour=hour, minute=minute)

    scheduler.start()
    return scheduler
