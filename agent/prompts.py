from pathlib import Path
from string import Template


PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"


class PromptLibrary:
    def __init__(self, version="v1", root=None):
        self.version = version
        self.root = Path(root) if root else PROMPTS_DIR
        self.directory = self.root / version
        if not self.directory.is_dir():
            raise FileNotFoundError(f"prompt version directory not found: {self.directory}")

    def raw(self, name):
        path = self.directory / f"{name}.md"
        if not path.is_file():
            raise FileNotFoundError(f"prompt not found: {path}")
        return path.read_text(encoding="utf-8")

    def render(self, name, **variables):
        template = Template(self.raw(name))
        return template.safe_substitute(**variables)

    def messages(self, name, **variables):
        system = self.render("system")
        user = self.render(name, **variables)
        return [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]

    def available(self):
        return sorted(path.stem for path in self.directory.glob("*.md"))

    def versions(self):
        return sorted(path.name for path in self.root.iterdir() if path.is_dir())
