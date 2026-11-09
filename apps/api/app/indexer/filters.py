"""Scanner rules: what to exclude, what is binary, what is source code."""

from __future__ import annotations

from pathlib import Path

from app.core.security import is_secret_dir, is_secret_file

DEFAULT_EXCLUDED_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".next",
        ".nuxt",
        ".output",
        ".turbo",
        ".cache",
        ".venv",
        ".tox",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "node_modules",
        "bower_components",
        "vendor",
        "venv",
        "env",
        "__pycache__",
        "dist",
        "build",
        "out",
        "coverage",
        "htmlcov",
        ".idea",
        ".vscode",
        "target",
        "bin",
        "obj",
    }
)

# Generated artefacts that are technically text but never useful in an explorer.
GENERATED_FILE_NAMES = frozenset(
    {
        "package-lock.json",
        "npm-shrinkwrap.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "poetry.lock",
        "pipfile.lock",
        "cargo.lock",
        "composer.lock",
        "gemfile.lock",
    }
)

GENERATED_SUFFIXES = (
    ".min.js",
    ".min.css",
    ".map",
    ".generated.ts",
    ".generated.tsx",
    ".generated.js",
    ".designer.cs",
)

BINARY_EXTENSIONS = frozenset(
    {
        ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".bmp", ".tif", ".tiff",
        ".pdf", ".zip", ".gz", ".tgz", ".tar", ".rar", ".7z", ".bz2", ".xz",
        ".exe", ".dll", ".so", ".dylib", ".bin", ".o", ".a", ".lib", ".class",
        ".jar", ".war", ".pyc", ".pyo", ".pyd", ".wasm", ".node", ".obj",
        ".woff", ".woff2", ".ttf", ".otf", ".eot",
        ".mp3", ".mp4", ".m4a", ".mov", ".avi", ".mkv", ".wav", ".flac", ".webm",
        ".db", ".sqlite", ".sqlite3", ".mdb",
    }
)

TEXT_EXTENSIONS = frozenset(
    {
        ".py", ".pyi", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx",
        ".json", ".jsonc", ".json5", ".md", ".mdx", ".txt", ".rst",
        ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".properties",
        ".css", ".scss", ".sass", ".less", ".html", ".htm", ".xml", ".svg",
        ".sh", ".bash", ".zsh", ".ps1", ".psm1", ".bat", ".cmd",
        ".sql", ".graphql", ".gql", ".prisma",
        ".rs", ".go", ".java", ".kt", ".kts", ".c", ".h", ".hh", ".cc", ".cpp",
        ".hpp", ".cs", ".rb", ".php", ".swift", ".scala", ".lua", ".pl",
        ".ex", ".exs", ".clj", ".dart", ".vue", ".svelte", ".astro",
        ".gitignore", ".gitattributes", ".editorconfig", ".dockerignore",
        ".prettierrc", ".eslintrc", ".babelrc", ".nvmrc", ".python-version",
    }
)

# Files without an extension that are still plain text and worth showing.
TEXT_FILENAMES = frozenset(
    {
        "dockerfile",
        "containerfile",
        "makefile",
        "rakefile",
        "gemfile",
        "procfile",
        "license",
        "licence",
        "readme",
        "changelog",
        "contributing",
        "authors",
        "notice",
        "copying",
        "todo",
    }
)

LANGUAGE_BY_EXTENSION: dict[str, str] = {
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".tsx": "tsx",
    ".py": "python",
    ".pyi": "python",
}


def extension_of(name: str) -> str:
    return Path(name).suffix.lower()


def is_excluded_dir(name: str, extra: tuple[str, ...] = ()) -> bool:
    lowered = name.lower()
    if lowered in DEFAULT_EXCLUDED_DIRS:
        return True
    if is_secret_dir(lowered):
        return True
    return lowered in {item.lower() for item in extra}


def is_excluded_file(name: str) -> bool:
    lowered = name.lower()

    if is_secret_file(lowered):
        return True
    if lowered in GENERATED_FILE_NAMES:
        return True
    if lowered.endswith(GENERATED_SUFFIXES):
        return True

    return False


def language_for(name: str) -> str | None:
    return LANGUAGE_BY_EXTENSION.get(extension_of(name))


def is_known_text(name: str) -> bool:
    lowered = name.lower()
    if lowered in TEXT_FILENAMES:
        return True
    suffix = extension_of(name)
    if suffix in TEXT_EXTENSIONS:
        return True
    # Dotfiles such as .gitignore where Path.suffix is empty.
    if not suffix and lowered.startswith("."):
        return True
    return False


def is_known_binary(name: str) -> bool:
    return extension_of(name) in BINARY_EXTENSIONS


def looks_binary(head: bytes) -> bool:
    """Heuristic for files whose extension does not tell us anything."""
    if not head:
        return False
    if b"\x00" in head:
        return True

    sample = head[:4096]
    control = sum(
        1
        for byte in sample
        if byte < 32 and byte not in (9, 10, 12, 13, 27, 8)
    )
    return control / len(sample) > 0.05
