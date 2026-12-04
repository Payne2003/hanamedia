from ..base import Page, scroll_page
from ..widgets import label


class VoicePage(Page):
    key = "voice"
    title = "AI Voice"

    def __init__(self, window):
        super().__init__(window)
        lay = scroll_page(self)
        lay.addWidget(label("AI Voice", "h1"))
        lay.addWidget(label("Đang port.", "muted"))
