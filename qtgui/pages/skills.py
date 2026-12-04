from ..base import Page, scroll_page
from ..widgets import label


class SkillsPage(Page):
    key = "skills"
    title = "AI Skill Center"

    def __init__(self, window):
        super().__init__(window)
        lay = scroll_page(self)
        lay.addWidget(label("AI Skill Center", "h1"))
        lay.addWidget(label("Đang port.", "muted"))
