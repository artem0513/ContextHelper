import json
from dataclasses import dataclass, field, fields
from pathlib import Path

from contexthelper.names import clean_variants, distinct_names, local_variants, name_key, plausible_name, tidy_name
from contexthelper.prompts import TRANSLATION_LANGUAGES

HOME = Path.home() / ".contexthelper"
SETTINGS_FILE = HOME / "settings.json"
LANGUAGES = ("auto", "en")
LEGACY_LANGUAGES = {"ru": "auto"}
ECHO_SECONDS = ("echo_hold_s", "echo_window_s", "echo_start_offset_s")
NON_NEGATIVE_SECONDS = ECHO_SECONDS + ("auto_finish_silence_s",)


def default_names() -> list[str]:
    return []


def default_roles() -> dict[str, dict[str, str]]:
    # Codex: empty, so each role uses the model chosen in the owner's Codex config
    return {"claude": {"review": "opus", "normal": "sonnet", "filter": "haiku", "hard": "opus"}, "codex": {}}


def default_import_folders() -> list[str]:
    """Where a session copied from another computer usually lands."""
    return ["~/Downloads", "~/Desktop"]


def default_hotkeys() -> dict[str, str]:
    return {"ask_now": "ctrl+alt+q", "toggle_active": "ctrl+alt+a"}


@dataclass
class Settings:
    engine: str = ""
    my_names: list[str] = field(default_factory=default_names)
    name_variants: dict[str, list[str]] = field(default_factory=dict)
    topics: list[str] = field(default_factory=list)
    pause_s: float = 1.7
    question_pause_s: float = 1.0
    min_words: int = 12
    monologue_s: float = 45.0
    my_pause_s: float = 2.0
    my_min_words: int = 12
    auto_finish_silence_s: float = 90.0
    live_text: bool = True
    voices: bool = True
    remember_voices: bool = True  # keep the voices the owner names, to show those people by name in later calls
    # where sessions from another computer are picked up by themselves: a folder, a share of that computer's
    # ~/.claude/projects, or one project folder in it
    import_folders: list[str] = field(default_factory=default_import_folders)
    check_updates: bool = True
    auto_update: bool = True  # at start, install a new version without asking (Windows; never during a meeting)
    update_url: str = ""  # where the release manifest is; empty: this project's GitHub releases
    passive_timeout_s: float = 240.0
    active_context_s: float = 150.0
    filter_enabled: bool = False
    echo_filter: bool = True
    echo_hold_s: float = 4.0
    echo_window_s: float = 8.0
    echo_start_offset_s: float = 0.5
    echo_similarity: float = 0.7
    sound: bool = True
    language: str = "auto"
    translate_to: str = "ru"
    mic_device: str = ""
    them_device: str = ""
    roles: dict[str, dict[str, str]] = field(default_factory=default_roles)
    meetings_dir: Path = HOME / "meetings"
    people_file: Path = HOME / "people.json"
    hotkeys: dict[str, str] = field(default_factory=default_hotkeys)
    ui_state: dict = field(default_factory=dict)
    path: Path = field(default=SETTINGS_FILE, repr=False, compare=False)

    @classmethod
    def load(cls, path: Path | None = None) -> "Settings":
        path = Path(path or SETTINGS_FILE)
        settings = cls(path=path)
        if not path.exists():
            return settings
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except json.JSONDecodeError as error:
            raise ValueError(f"{path}: {error}") from None
        if not isinstance(data, dict):
            raise ValueError(f"{path}: expected a JSON object")
        for f in fields(cls):
            if f.name != "path" and f.name in data:
                try:
                    setattr(settings, f.name, convert(getattr(settings, f.name), data[f.name]))
                except (TypeError, ValueError) as error:
                    raise ValueError(f"{path}: {f.name}: {error}") from None
        settings.language = LEGACY_LANGUAGES.get(settings.language, settings.language)
        if settings.language not in LANGUAGES:
            raise ValueError(f"{path}: language: expected one of {', '.join(LANGUAGES)}")
        if settings.translate_to not in TRANSLATION_LANGUAGES:
            raise ValueError(f"{path}: translate_to: expected one of {', '.join(TRANSLATION_LANGUAGES)}")
        if not 0 < settings.echo_similarity <= 1:
            raise ValueError(f"{path}: echo_similarity: expected a number above 0 and at most 1")
        for name in NON_NEGATIVE_SECONDS:
            if not getattr(settings, name) >= 0:
                raise ValueError(f"{path}: {name}: expected a number of seconds, 0 or more")
        return settings

    def address_names(self) -> list[str]:
        if len(self.my_names) != 1:
            return distinct_names(self.my_names)
        name = self.my_names[0]
        cached = clean_variants(self.name_variants.get(name_key(name))) or []
        return distinct_names([name, *local_variants(name), *cached])

    def name_to_expand(self) -> str:
        if len(self.my_names) != 1:
            return ""
        name = tidy_name(self.my_names[0])
        if plausible_name(name) and not local_variants(name) and clean_variants(
                self.name_variants.get(name_key(name))) is None:
            return name
        return ""

    def models(self, engine: str) -> dict[str, str]:
        return dict(self.roles.get(engine, {}))

    def to_dict(self) -> dict:
        data = {f.name: getattr(self, f.name) for f in fields(self) if f.name != "path"}
        data["meetings_dir"] = str(self.meetings_dir)
        data["people_file"] = str(self.people_file)
        return data

    def save(self, path: Path | None = None) -> Path:
        self.path = Path(path or self.path)
        return self.write(self.to_dict())

    def save_fields(self, *names: str) -> Path:
        data = json.loads(self.path.read_text(encoding="utf-8-sig")) if self.path.exists() else {}
        if not isinstance(data, dict):
            raise ValueError(f"{self.path}: expected a JSON object")
        values = self.to_dict()
        data.update({name: values[name] for name in names})
        return self.write(data)

    def write(self, data: dict) -> Path:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return self.path


def convert(default, value):
    if isinstance(default, bool):
        if not isinstance(value, bool):
            raise TypeError("expected true or false")
        return value
    if isinstance(default, (int, float)):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError("expected a number")
        if isinstance(default, int) and value != int(value):
            raise ValueError("expected a whole number")
        return type(default)(value)
    if isinstance(default, Path):
        if not isinstance(value, str) or not value.strip():
            raise TypeError("expected a folder path")
        return Path(value).expanduser()
    if isinstance(default, str):
        if not isinstance(value, str):
            raise TypeError("expected a string")
        return value
    if isinstance(default, list):
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise TypeError("expected a list of strings")
        return list(value)
    if isinstance(default, dict):
        if not isinstance(value, dict):
            raise TypeError("expected an object")
        return merge(default, value)
    return value


def merge(default: dict, value: dict) -> dict:
    result = dict(default)
    for key, item in value.items():
        if isinstance(result.get(key), dict) and isinstance(item, dict):
            result[key] = merge(result[key], item)
        else:
            result[key] = item
    return result
