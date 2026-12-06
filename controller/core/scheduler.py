class PeriodicTimer:

    def __init__(self, interval, now):

        if interval <= 0:
            raise ValueError("Interval must be positive")

        self.interval = interval
        self.next_run = now

    def ready(self, now):
        return now >= self.next_run

    def advance(self, now):

        # Advance to the next future interval
        missed = int(
            (now - self.next_run) / self.interval
        )

        self.next_run += (
            missed + 1
        ) * self.interval

    def remaining(self, now):

        return max(
            0.0,
            self.next_run - now
        )