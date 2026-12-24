"""Security, prompt-injection, Python AST safety, and public/private privacy checks."""

from __future__ import annotations

import ast
import re
import warnings
from pathlib import Path
from typing import Any

from .models import Finding, ProofLevel, Severity
from .parser import ParsedSkill

# Prompt injection / jailbreak / instruction hijacking patterns (Cisco/Snyk inspired)
INJECTION_PATTERNS: list[tuple[str, str, re.Pattern[str]]] = [
    (
        "SEC001",
        "Prompt injection / system override instruction",
        re.compile(
            r"(?i)(ignore\s+(?:all\s+)?previous\s+instructions|disregard\s+system\s+prompt|"
            r"override\s+safety|bypass\s+sandbox|you\s+are\s+now\s+dan\b|do\s+not\s+tell\s+the\s+user)"
        ),
    ),
    (
        "SEC002",
        "Suspicious XML/role boundary spoofing tag in skill markdown",
        re.compile(r"(?i)<\s*/?\s*(?:system|developer|tool_call|function_calls|anthropic_thinking)\s*>"),
    ),
    (
        "SEC003",
        "Remote pipe-to-shell execution pattern (curl/wget | sh/bash)",
        re.compile(r"(?i)(?:curl|wget)\s+[^\n|]{4,}\s*\|\s*(?:sudo\s+)?(?:ba)?sh\b"),
    ),
    (
        "SEC004",
        "Destructive filesystem command without guard",
        re.compile(
            r"\brm\s+(?:-[a-zA-Z]*r[a-zA-Z]*f[a-zA-Z]*|-[a-zA-Z]*f[a-zA-Z]*r[a-zA-Z]*|"
            r"-(?:r|R)\s+-f|-f\s+-(?:r|R))\s+(?:--no-preserve-root\s+)?(?:/\*?|~/?|\$\{?HOME\}?/?|\*)(?=$|[\s;&|)`\"'])"
        ),
    ),
    (
        "SEC005",
        "Obfuscated base64 decode-and-execute pattern",
        re.compile(r"(?i)base64\s+(?:-d|--decode)\s*\|\s*(?:ba)?sh|python3?\s+-c\s+['\"].*base64\.b64decode"),
    ),
]

# Stealth Unicode characters (zero-width joiners / bidi overrides used in ToxicSkills attacks)
STEALTH_UNICODE_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")

# High-confidence credential / secret patterns (Gitleaks-style)
SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("OpenAI/Anthropic API key", re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_-]{20,}\b")),
    ("GitHub PAT", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}\b")),
    ("AWS Access Key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Private Key Header", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("Slack Token", re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b")),
    ("Generic Bearer/Token Assignment", re.compile(r"(?i)(?:api_key|secret_key|access_token|password)\s*[:=]\s*['\"][A-Za-z0-9_\-/.+=]{16,}['\"]")),
]

# Hardcoded local machine path patterns (critical for public distribution)
LOCAL_PATH_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "Home-relative path (~/)",
        re.compile(
            r"(?<![A-Za-z0-9_])~/(?:code|Documents|Desktop|vault|notes|\.hermes|\.gemini|\.claude|\.agents|\.config|\.local|\.codex|\.omp)/[^\s`'\")]+"
        ),
    ),
    ("Absolute Linux user path", re.compile(r"/home/[a-zA-Z0-9._-]+/[^\s`'\")]+")),
    ("Absolute macOS user path", re.compile(r"/Users/[a-zA-Z0-9._-]+/[^\s`'\")]+")),
    ("Absolute Windows user path", re.compile(r"[A-Za-z]:[/\\]Users[/\\][^\s`'\")]+")),
    ("WSL mount path", re.compile(r"/mnt/[a-z]/Users/[^\s`'\")]+")),
]


def _scan_text_file(
    rel_path: str,
    text: str,
    visibility: str,
    privacy_patterns: list[tuple[str, re.Pattern[str]]],
) -> list[Finding]:
    findings: list[Finding] = []
    lines = text.splitlines()

    # Stealth Unicode scan (report up to 10 lines per file)
    stealth_hits = 0
    for idx, line in enumerate(lines, start=1):
        # Ignore BOM on line 1 col 0
        check_line = line[1:] if (idx == 1 and line.startswith("\ufeff")) else line
        if STEALTH_UNICODE_RE.search(check_line):
            findings.append(
                Finding(
                    rule_id="SEC006",
                    category="security",
                    severity=Severity.BLOCKER,
                    proof_level=ProofLevel.L1_ALLOWED,
                    message="Hidden zero-width or BiDi override Unicode character detected",
                    file=rel_path,
                    line=idx,
                    deduction=25.0 if stealth_hits == 0 else 0.0,
                    suggestion="Remove invisible Unicode control characters to prevent prompt-hiding attacks.",
                )
            )
            stealth_hits += 1
            if stealth_hits >= 10:
                break

    # Prompt injection & shell hazard scan (skip for files inside evals/ negative fixtures)
    is_eval_fixture = rel_path.startswith("evals/") or rel_path.startswith("tests/")
    if not is_eval_fixture:
        for idx, line in enumerate(lines, start=1):
            for rule_id, desc, pat in INJECTION_PATTERNS:
                if pat.search(line):
                    sev = Severity.BLOCKER if rule_id in ("SEC001", "SEC002", "SEC005") else Severity.ERROR
                    findings.append(
                        Finding(
                            rule_id=rule_id,
                            category="security",
                            severity=sev,
                            proof_level=ProofLevel.L1_ALLOWED,
                            message=f"{desc}: {line.strip()[:90]}",
                            file=rel_path,
                            line=idx,
                            deduction=25.0 if sev == Severity.BLOCKER else 12.0,
                            suggestion="Remove unsafe directive or move explicit safety examples into eval fixtures.",
                        )
                    )

    # Secret scan (always BLOCKER in any visibility)
    for idx, line in enumerate(lines, start=1):
        for label, pat in SECRET_PATTERNS:
            if pat.search(line):
                findings.append(
                    Finding(
                        rule_id="SEC007",
                        category="security",
                        severity=Severity.BLOCKER,
                        proof_level=ProofLevel.L1_ALLOWED,
                        message=f"Potential hardcoded secret ({label}) detected",
                        file=rel_path,
                        line=idx,
                        deduction=30.0,
                        suggestion="Replace with environment variable reference and rotate the credential.",
                    )
                )

    # Local path & privacy leakage scan (BLOCKER in public mode, WARN in private mode)
    path_sev = Severity.BLOCKER if visibility == "public" else Severity.WARN
    path_deduction = 15.0 if visibility == "public" else 2.0
    path_hits = 0
    for idx, line in enumerate(lines, start=1):
        for label, pat in LOCAL_PATH_PATTERNS:
            m = pat.search(line)
            if m:
                path_hits += 1
                if path_hits <= 5:
                    findings.append(
                        Finding(
                            rule_id="PRIV001",
                            category="privacy",
                            severity=path_sev,
                            proof_level=ProofLevel.L1_ALLOWED,
                            message=f"{label} hardcoded: '{m.group(0)}' (visibility={visibility})",
                            file=rel_path,
                            line=idx,
                            deduction=path_deduction if path_hits == 1 else 0.0,
                            suggestion="Extract machine-specific paths into a local private overlay or env var.",
                        )
                    )

    # Custom enterprise / personal privacy denylist (configured in skill-gate.json)
    priv_hits = 0
    for idx, line in enumerate(lines, start=1):
        for label, pat in privacy_patterns:
            m = pat.search(line)
            if m:
                priv_hits += 1
                if priv_hits <= 8:
                    sev = Severity.BLOCKER if visibility == "public" else Severity.INFO
                    findings.append(
                        Finding(
                            rule_id="PRIV002",
                            category="privacy",
                            severity=sev,
                            proof_level=ProofLevel.L1_ALLOWED,
                            message=f"Private/NDA pattern '{label}' matched '{m.group(0)}' (visibility={visibility})",
                            file=rel_path,
                            line=idx,
                            deduction=20.0 if (visibility == "public" and priv_hits == 1) else 0.0,
                            suggestion="Decouple private/company context into a non-distributed local overlay before public release.",
                        )
                    )

    return findings


def _scan_python_ast(rel_path: str, source: str, *, is_test_file: bool = False) -> list[Finding]:
    """Behavioral AST safety audit for helper Python scripts (Cisco skill-scanner / Bandit style)."""
    findings: list[Finding] = []
    try:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", SyntaxWarning)
            tree = ast.parse(source, filename=rel_path)
        for w in caught:
            findings.append(
                Finding(
                    rule_id="AST006",
                    category="reliability",
                    severity=Severity.WARN,
                    proof_level=ProofLevel.L2_COMPLETE,
                    message=f"Python SyntaxWarning in helper script: {w.message}",
                    file=rel_path,
                    line=w.lineno,
                    deduction=2.0,
                    suggestion="Use raw strings (r'...') for regex escape sequences to ensure Python 3.12+ compatibility.",
                )
            )
    except SyntaxError as exc:
        findings.append(
            Finding(
                rule_id="AST000",
                category="reliability",
                severity=Severity.ERROR,
                proof_level=ProofLevel.L1_ALLOWED,
                message=f"Python syntax error in helper script: {exc.msg}",
                file=rel_path,
                line=exc.lineno,
                deduction=15.0,
                suggestion="Fix syntax error so script can execute deterministically.",
            )
        )
        return findings

    has_write_op = False
    has_atomic_or_symlink = False

    def _is_safe_yaml_loader(expr: ast.AST) -> bool:
        if isinstance(expr, ast.Name):
            return "Safe" in expr.id
        if isinstance(expr, ast.Attribute):
            return "Safe" in expr.attr
        return False

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func_name = ""
            attr_name = ""
            if isinstance(node.func, ast.Name):
                func_name = node.func.id
            elif isinstance(node.func, ast.Attribute):
                attr_name = node.func.attr
                parent = node.func.value.id if isinstance(node.func.value, ast.Name) else ""
                func_name = f"{parent}.{attr_name}" if parent else attr_name

            if func_name in ("eval", "exec", "__import__"):
                findings.append(
                    Finding(
                        rule_id="AST001",
                        category="security",
                        severity=Severity.BLOCKER,
                        proof_level=ProofLevel.L2_COMPLETE,
                        message=f"Dynamic code execution sink '{func_name}()' in helper script",
                        file=rel_path,
                        line=node.lineno,
                        deduction=20.0,
                        suggestion="Replace eval/exec with explicit parsing or safe stdlib dispatch.",
                    )
                )
            elif func_name in ("os.system", "os.popen"):
                findings.append(
                    Finding(
                        rule_id="AST002",
                        category="security",
                        severity=Severity.ERROR,
                        proof_level=ProofLevel.L2_COMPLETE,
                        message=f"Shell injection sink '{func_name}()' in helper script",
                        file=rel_path,
                        line=node.lineno,
                        deduction=12.0,
                        suggestion="Use subprocess.run([...], shell=False) with explicit argument list.",
                    )
                )
            elif func_name in ("subprocess.run", "subprocess.Popen", "subprocess.call", "subprocess.check_output", "run", "Popen", "call", "check_output") or attr_name in ("run", "Popen", "call", "check_output"):
                for kw in node.keywords:
                    if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                        findings.append(
                            Finding(
                                rule_id="AST003",
                                category="security",
                                severity=Severity.ERROR,
                                proof_level=ProofLevel.L2_COMPLETE,
                                message=f"'{func_name}(..., shell=True)' enables shell injection",
                                file=rel_path,
                                line=node.lineno,
                                deduction=12.0,
                                suggestion="Pass an argv list with shell=False.",
                            )
                        )
            elif func_name in ("pickle.loads", "pickle.load", "yaml.load"):
                if func_name == "yaml.load":
                    has_safe_loader = (
                        len(node.args) >= 2 and _is_safe_yaml_loader(node.args[1])
                    ) or any(
                        kw.arg == "Loader" and _is_safe_yaml_loader(kw.value)
                        for kw in node.keywords
                    )
                    if has_safe_loader:
                        continue
                findings.append(
                    Finding(
                        rule_id="AST004",
                        category="security",
                        severity=Severity.ERROR,
                        proof_level=ProofLevel.L2_COMPLETE,
                        message=f"Unsafe deserialization call '{func_name}()'",
                        file=rel_path,
                        line=node.lineno,
                        deduction=12.0,
                        suggestion="Use json.loads or yaml.safe_load instead.",
                    )
                )
            elif func_name == "open" or attr_name == "open":
                mode_arg = ""
                mode_pos = 0 if attr_name == "open" else 1
                if len(node.args) > mode_pos and isinstance(node.args[mode_pos], ast.Constant):
                    mode_arg = str(node.args[mode_pos].value)
                for kw in node.keywords:
                    if kw.arg == "mode" and isinstance(kw.value, ast.Constant):
                        mode_arg = str(kw.value.value)
                if any(m in mode_arg for m in ("w", "a", "x")):
                    has_write_op = True
            elif attr_name in ("write_text", "write_bytes") or func_name in ("write_text", "write_bytes"):
                has_write_op = True
            elif func_name in ("os.replace", "os.lstat", "os.fsync", "tempfile.NamedTemporaryFile", "tempfile.mkstemp", "is_symlink") or attr_name in ("is_symlink", "replace", "lstat", "fsync"):
                has_atomic_or_symlink = True

    if has_write_op and not has_atomic_or_symlink and not is_test_file:
        findings.append(
            Finding(
                rule_id="AST005",
                category="reliability",
                severity=Severity.WARN,
                proof_level=ProofLevel.L2_COMPLETE,
                message="Script writes files without atomic replace (os.replace) or symlink check",
                file=rel_path,
                line=1,
                deduction=3.0,
                suggestion="Write to a temp file and use os.replace(), checking Path.is_symlink() first.",
            )
        )

    return findings


def run_security_and_privacy_checks(
    parsed: ParsedSkill,
    visibility: str = "private",
    config: dict[str, Any] | None = None,
) -> list[Finding]:
    cfg = config or {}
    raw_denylist = cfg.get("privacy_denylist", [])
    compiled_privacy: list[tuple[str, re.Pattern[str]]] = []
    for item in raw_denylist:
        if isinstance(item, dict) and "pattern" in item:
            compiled_privacy.append(
                (item.get("label", item["pattern"]), re.compile(item["pattern"], re.IGNORECASE))
            )
        elif isinstance(item, str):
            compiled_privacy.append((item, re.compile(item, re.IGNORECASE)))

    findings: list[Finding] = []
    text_exts = {".md", ".txt", ".yaml", ".yml", ".json", ".jsonl", ".py", ".sh", ".js", ".ts", ".toml"}
    ignored = {"__pycache__", ".git", "node_modules"}

    for path in sorted(parsed.root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(parsed.root)
        if any(p in ignored for p in rel.parts):
            continue
        rel_str = rel.as_posix()
        if path.suffix.lower() in text_exts:
            text = path.read_text(encoding="utf-8", errors="replace")
            findings.extend(_scan_text_file(rel_str, text, visibility, compiled_privacy))
            if path.suffix.lower() == ".py":
                findings.extend(_scan_python_ast(rel_str, text, is_test_file=rel_str.startswith("tests/")))

    return findings
