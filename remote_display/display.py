"""Remote dashboard view model plus a small built-in TFT renderer."""
import math

WHITE = 0xFFFFFF
GREEN = 0x00FF88
RED = 0xFF4444
YELLOW = 0xFFCC00
GRAY = 0xAAAAAA
BLUE = 0x66BBFF


def number(value, pattern='{:.1f}'):
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return pattern.format(value)
    return '--'


def duration(value):
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value) or value < 0:
        return '--'
    # Avoid giant integer conversions from an unexpected packet value.
    if value >= 3600000:
        return '999h+'
    seconds = int(value)
    if seconds >= 3600:
        return '{}h {:02d}m'.format(seconds // 3600, seconds // 60 % 60)
    if seconds >= 60:
        return '{}m {:02d}s'.format(seconds // 60, seconds % 60)
    return '{}s'.format(seconds)


def shutdown_failed(data):
    return any(data.get(key) == 'STOP FAILED' for key in
               ('pump_status', 'auger_status', 'mixer_status', 'timed_status'))


def warning(data):
    if shutdown_failed(data):
        return 'CUT MOTOR POWER', str(data.get('fault') or 'Stop not confirmed'), RED
    if data.get('fault') is not None:
        return 'CHECK MAIN UNIT', str(data['fault']), RED
    if data.get('overflow_warning') is True:
        return 'OVERFLOW WARNING', 'Inspect starter level', YELLOW
    return None


def page(title, color, lines, footer):
    return (title, color, tuple(lines), footer)


def make_view(data, last_data=None, age=None, rssi=None, error=None, channel=6):
    """Pure function. No hardware, no state mutation, no commands sent."""
    if data is None:
        prior = warning(last_data) if last_data is not None else None
        if prior:
            return page(prior[0], prior[2], ['LAST REPORT - NOT LIVE', prior[1],
                        'Verify at main unit', 'No current motor status'],
                        'STALE | Last RX ' + duration(age))
        if error is not None:
            return page('RADIO OFFLINE', RED, [str(error), 'Radio retries automatically',
                        'No live readings', 'Check main unit locally'], 'Mandy Prime | Monitor only')
        if last_data is None:
            return page('WAITING FOR MAIN', YELLOW, ['ESP-NOW channel {}'.format(channel),
                        'Waiting for complete snapshot', 'No live readings yet', 'Start controller ESP32'],
                        'Mandy Prime | Monitor only')
        return page('TELEMETRY STALE', YELLOW, ['Last RX: ' + duration(age) + ' ago',
                    'Main may be sampling or feeding', 'Live values unavailable', 'Check main unit for status'],
                    'Auto resumes on fresh data')

    footer = 'RX {} ago | {} dBm'.format(duration(age), number(rssi, '{:.0f}'))
    alert = warning(data)
    if alert:
        return page(alert[0], alert[2], [alert[1], 'Reported by controller',
                    'Inspect main unit locally', 'Monitor only - no remote stop'], footer)
    mode = data.get('mode')
    if mode in ('STANDBY', 'RESUMING', 'INITIALIZING'):
        return page(mode, YELLOW, ['Controller reported ' + mode.lower(),
                    'Monitor only', 'Use main unit A0 button', 'Live updates may pause'], footer)
    if data.get('feeding_active') is True or data.get('motor_running') is True:
        stage = str(data.get('feeding_status') or 'UNKNOWN')
        if data.get('feeding_active') is not True:
            stage = 'MOTOR JOB'
        return page('FEED: ' + stage if stage != 'MOTOR JOB' else stage, YELLOW,
                    ['Water: {} g'.format(number(data.get('water_added_g'))),
                     'Flour: {} g'.format(number(data.get('flour_added_g'))),
                     'Last reported stage only', 'Check main unit for progress'], footer)
    if mode != 'MONITORING':
        return page('MAIN STATUS', YELLOW, ['Mode: ' + str(mode), 'Unknown operating state',
                    'Check main unit', 'Monitor only'], footer)
    h = number(data.get('height_mm')) if data.get('tof_valid') is True else '--'
    t = number(data.get('temperature_c')) if data.get('hygrometer_valid') is True else '--'
    rh = number(data.get('humidity_pct')) if data.get('hygrometer_valid') is True else '--'
    lines = [
        'Height: {} mm | age {}'.format(h, duration(data.get('tof_age_s'))),
        'Temp: {} C   RH: {}%'.format(t, rh),
        'Rise: {}%   Rate: {} mm/h'.format(number(data.get('rise_pct')), number(data.get('growth_rate_mm_hr'), '{:+.1f}')),
        'Cycle: {} {}'.format(str(data.get('cycle_status') or '--'), duration(data.get('cycle_elapsed_s'))),
        'Pred: {} mm  Mass: {} g'.format(number(data.get('predicted_height_mm')),
                 number(data.get('mass_g')) if data.get('load_cell_valid') is True else '--'),
    ]
    if data.get('feeding_status') == 'COMPLETE':
        lines[3] = 'Last feed complete | ' + str(data.get('cycle_status') or '--')
    elif data.get('feeding_status') in ('STOPPED', 'FAULT'):
        lines[3] = 'Last feed ' + data['feeding_status'] + ' | inspect'
    return page('MANDY PRIME', GREEN, lines, footer)


class Dashboard:
    """One stable group; change text only when needed. No external TFT driver."""
    def __init__(self, screen):
        import displayio
        import terminalio
        from adafruit_display_text import label
        self.screen = screen
        self.group = displayio.Group()
        self.width = screen.width
        self.height = screen.height
        font_w, font_h = terminalio.FONT.get_bounding_box()
        self.cols = max(1, (self.width - 10) // font_w)
        # Seven rows on the normal 240x135 TFT, compact on smaller displays.
        self.title_scale = 2 if self.width >= 200 and self.height >= 125 else 1
        top = font_h * self.title_scale + 6
        spacing = (self.height - top - font_h - 3) // 5
        if spacing < font_h:
            raise RuntimeError('Display too small for dashboard: {}x{}'.format(self.width, self.height))
        self.labels = []
        for index in range(7):
            scale = self.title_scale if index == 0 else 1
            y = font_h * scale // 2 + 3 if index == 0 else top + (index-1)*spacing + font_h//2
            item = label.Label(terminalio.FONT, text=' ', color=WHITE, scale=scale, x=5, y=y)
            self.group.append(item)
            self.labels.append(item)
        self.screen.root_group = self.group

    def render(self, view):
        title, color, lines, footer = view
        rows = [title] + list(lines[:5])
        while len(rows) < 6:
            rows.append('')
        rows.append(footer)
        for index, (item, text) in enumerate(zip(self.labels, rows)):
            limit = self.cols
            if index == 0:
                scale = self.title_scale if len(text) <= self.cols // self.title_scale else 1
                if item.scale != scale:
                    item.scale = scale
                limit = self.cols // scale
            # Fixed-width built-in font, no control chars or unsupported unicode.
            text = ''.join(c if ' ' <= c <= '~' else '?' for c in text)
            if len(text) > limit:
                text = text[:max(0, limit-1)] + '~'
            text = text or ' '
            new_color = color if index == 0 else GRAY if index == 6 else WHITE
            if item.text != text:
                item.text = text
            if item.color != new_color:
                item.color = new_color
