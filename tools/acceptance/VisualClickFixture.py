"""功能：提供可逆的截图/点击真机验收窗口。参数为随机标题和回执文件。"""
import ctypes
import sys
import tkinter as tk
from pathlib import Path


class VisualClickFixture:
    """只有彩色区能触发独立状态回执。"""

    def run(self, title, receipt):
        """title 为独有窗口标题，receipt 为隔离目录中的单击计数文件。"""
        ctypes.windll.user32.SetProcessDPIAware()
        window = tk.Tk()
        window.title(title)
        window.geometry("420x220+150+150")
        window.attributes("-topmost", True)
        canvas = tk.Canvas(window, bg="#202020", highlightthickness=0)
        canvas.pack(fill="both", expand=True)
        box = canvas.create_rectangle(161, 87, 325, 147, fill="#FB19DB", width=0)
        canvas.create_text(243, 69, text="SynLove isolated click", fill="white")
        count = 0

        def on_click(event):
            """event 为当前窗口的实际鼠标按下位置。"""
            nonlocal count
            if 161 <= event.x <= 325 and 87 <= event.y <= 147:
                count += 1
                canvas.itemconfigure(box, fill="#19E862")
                receipt.write_text(str(count), encoding="utf8")

        canvas.bind("<Button-1>", on_click)
        window.after(100, window.focus_force)
        window.mainloop()


if __name__ == "__main__":
    VisualClickFixture().run(sys.argv[1], Path(sys.argv[2]))
