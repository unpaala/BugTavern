# -*- coding: utf-8 -*-
"""托盘常驻（2026-11-30 用户：关窗收进托盘而不是退出）。

pystray 自带消息循环，必须跑独立线程；pywebview 的窗口方法也不能在任意线程乱调，
所以托盘回调只做一件事：把动作转交给主流程（window.hide/show/destroy 本身是线程安全的）。

台账 #85（2026-12-21）：菜单项和悬停提示跟着界面语言走（文案取自 adapters/ui/i18n.json，
和网页界面同一张键表）。文字写成函数 —— pystray 每次重建菜单时现取，所以界面里切了语言、
调用 set_locale() 之后，下一次右键托盘就是新语言，不用重启。
"""
import threading

import pystray
from PIL import Image

from adapters import ui_text
from core.locales import DEFAULT_LOCALE, normalize_locale


class Tray:
    def __init__(self, title, icon_path, on_show, on_quit, locale=DEFAULT_LOCALE):
        self._on_show = on_show
        self._on_quit = on_quit
        self.locale = normalize_locale(locale)
        self._img = self._load_icon(icon_path)
        menu = pystray.Menu(
            pystray.MenuItem(lambda _item: ui_text.text(self.locale, "tray.show"),
                             self._show, default=True),
            pystray.MenuItem(lambda _item: ui_text.text(self.locale, "tray.quit"), self._quit),
        )
        self._icon = pystray.Icon("bugtavern", self._img, title, menu)

    def set_locale(self, locale):
        """界面里换了语言：悬停提示立刻换，菜单重建一次（下次弹出就是新语言）。失败不影响托盘。"""
        self.locale = normalize_locale(locale)
        try:
            self._icon.title = ui_text.product_title(self.locale)
            self._icon.update_menu()
        except Exception:                              # noqa: BLE001
            pass

    @staticmethod
    def _load_icon(icon_path):
        try:
            im = Image.open(icon_path)
            sizes = im.info.get("sizes") or set()
            for want in ((64, 64), (48, 48), (32, 32)):
                if want in sizes:
                    im.size = want
                    break
            return im.convert("RGBA")
        except Exception:                                  # noqa: BLE001
            return Image.new("RGBA", (64, 64), (21, 16, 12, 255))

    def _show(self, *_a):
        try:
            self._on_show()
        except Exception:                                  # noqa: BLE001
            pass

    def _quit(self, *_a):
        try:
            self._on_quit()
        finally:
            try:
                self._icon.stop()
            except Exception:                              # noqa: BLE001
                pass

    def start(self):
        threading.Thread(target=self._icon.run, daemon=True).start()

    def stop(self):
        try:
            self._icon.stop()
        except Exception:                                  # noqa: BLE001
            pass
