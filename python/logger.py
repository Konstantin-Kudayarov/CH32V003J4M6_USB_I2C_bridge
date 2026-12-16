import logging
import sys
from colorlog import ColoredFormatter



class HTMLFormatter(logging.Formatter):
    ANSI_TO_HEX = {
        'black': '#000000', 'red': '#ff0000', 'green': '#00ff00',
        'yellow': '#ffff00', 'blue': '#0000ff', 'magenta': '#ff00ff',
        'cyan': '#00ffff', 'white': '#ffffff',
        'bold_black': '#7f7f7f', 'bold_red': '#ff5555', 'bold_green': '#55ff55',
        'bold_yellow': '#ffff55', 'bold_blue': '#5555ff', 'bold_magenta': '#ff55ff',
        'bold_cyan': '#55ffff', 'bold_white': '#ffffff'
    }
    div_style = (
        "font-family: monospace; "
        "color-scheme: light dark; "  # Поддержка системной темы
        "padding: 3px; "
        "border-bottom: 1px solid #333; "
        "white-space: pre-wrap; "  # Перенос пробелов и строк
        "word-break: break-word;"  # Разрыв длинных слов
    )

    def __init__(self, log_colors=None):
        # Исправляем TypeError: передаем пустую строку вместо None
        super().__init__(fmt="")
        self.log_colors = log_colors or {}

    def _get_css_style(self, levelname):
        config = self.log_colors.get(levelname, 'white').lower()
        parts = [p.strip() for p in config.split(',')]

        styles = ["padding: 2px 5px", "border-radius: 3px", "font-weight: bold"]

        # Сначала собираем все стили из конфига
        has_bg = False
        for p in parts:
            if p.startswith('bg_'):
                c_name = p.replace('bg_', '')
                hex_v = self.ANSI_TO_HEX.get(c_name, c_name)
                styles.append(f"background-color: {hex_v}")
                has_bg = True  # Помечаем, что фон задан
            else:
                hex_v = self.ANSI_TO_HEX.get(p, p)
                styles.append(f"color: {hex_v}")
        if has_bg:
            styles.append("border: 1px solid black")
        # Условие: если фона НЕТ вообще, принудительно делаем текст белым (для темной темы)
        # Если фон ЕСТЬ, а цвет текста НЕ задан, тогда ставим черный.
        # Но у вас задано 'red,bg_white', значит будет и фон, и красный текст.
        return "; ".join(styles)

    def format(self, record):
        time = self.formatTime(record)
        style = self._get_css_style(record.levelname)

        # Исправлено: убрали лишние кавычки и закрывающий тег </div> в начале
        return (
            f'<div style="{self.div_style}">'
            f'<span style="color: #888;">[{time}]</span> '
            f'<span style="{style}">{record.levelname}</span> '
            f'<span style="color: #569cd6;">{record.name}</span>: '
            f'<span>{record.getMessage()}</span>'
            f'</div>'
        )
class Logger:
    default_format = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    log_colors = {'DEBUG': 'cyan', 'INFO': 'green', 'WARNING': 'yellow', 'ERROR': 'red', 'CRITICAL': 'red,bg_white'}
    colored_format = "%(asctime)s - %(name)s - %(log_color)s%(levelname)s%(reset)s - %(message)s"

    file_format = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    file_html_format = '<tr><td>%(asctime)s</td><td>%(levelname)s</td><td>%(message)s</td></tr>'

    @staticmethod
    def get_logger(name, console=True, file_name=None, colored=False, html_file=False):
        logger1 = logging.getLogger(name)
        logger1.setLevel(logging.DEBUG)
        if console:
            c_handler = logging.StreamHandler(sys.stdout)
            if colored:
                formatter = ColoredFormatter(Logger.colored_format, log_colors=Logger.log_colors)
            else:
                formatter = logging.Formatter(Logger.default_format)
            c_handler.setFormatter(formatter)
            logger1.addHandler(c_handler)
        if file_name:
            f_handler = logging.FileHandler(file_name, encoding='utf-8')
            if html_file:
                if not colored:
                    html_frm = Logger.file_html_format
                    f_handler.setFormatter(logging.Formatter(html_frm))
                else:
                    f_handler.setFormatter(HTMLFormatter(Logger.log_colors))

            else:
                f_handler.setFormatter(logging.Formatter(Logger.default_format))
            logger1.addHandler(f_handler)
        return logger1
