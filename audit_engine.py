from __future__ import annotations

import asyncio
import base64
import json
import math
import os
import re
import statistics
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, Iterable, List, Optional, Sequence, Tuple


SOURCE_EXTS = {
    ".py",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".java",
    ".go",
    ".rb",
    ".php",
    ".cs",
    ".cpp",
    ".c",
    ".rs",
    ".kt",
    ".swift",
    ".sql",
}

FRONTEND_EXTS = {".js", ".jsx", ".ts", ".tsx", ".css", ".scss", ".html", ".vue", ".svelte"}
BACKEND_EXTS = {".py", ".js", ".ts", ".java", ".go", ".rb", ".php", ".cs", ".rs", ".sql"}
TEST_HINTS = ("test", "tests", "__tests__", "spec", "pytest", "jest", "cypress", "playwright")
DOC_HINTS = ("readme", "docs/", "doc/", "openapi", "swagger", "api.md")
SECURITY_HINTS = ("auth", "login", "password", "token", "secret", "session", "jwt", "oauth")
DB_HINTS = ("db", "database", "sql", "query", "model", "schema", "migration", "prisma")
ARCHITECTURE_DIRS = {
    "src",
    "app",
    "components",
    "services",
    "controllers",
    "models",
    "views",
    "routes",
    "api",
    "domain",
    "lib",
    "utils",
    "hooks",
    "middleware",
    "repositories",
    "schemas",
}


def clamp(value: float, low: float = 1.0, high: float = 10.0) -> float:
    return round(max(low, min(high, value)), 1)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_iso(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def split_lines(value: Any) -> List[str]:
    if not value:
        return []
    if isinstance(value, str):
        return [line.strip() for line in value.splitlines() if line.strip()]
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return []


def path_ext(path: str) -> str:
    lower = path.lower()
    if "." not in lower.rsplit("/", 1)[-1]:
        return ""
    return "." + lower.rsplit(".", 1)[-1]


def basename(path: str) -> str:
    return path.replace("\\", "/").rsplit("/", 1)[-1]


def dirname_parts(path: str) -> List[str]:
    parts = path.replace("\\", "/").split("/")
    return [part.lower() for part in parts[:-1] if part]


def parse_repo_reference(value: str) -> Optional[Tuple[str, str]]:
    value = value.strip()
    if not value:
        return None
    shorthand = re.fullmatch(r"([\w.-]+)/([\w.-]+)", value)
    if shorthand:
        return shorthand.group(1), shorthand.group(2).removesuffix(".git")
    parsed = urllib.parse.urlparse(value)
    if "github.com" not in parsed.netloc.lower():
        return None
    parts = [part for part in parsed.path.split("/") if part]
    if len(parts) < 2:
        return None
    return parts[0], parts[1].removesuffix(".git")


class GitHubAPIError(RuntimeError):
    pass


class GitHubClient:
    def __init__(self) -> None:
        self.token = os.getenv("GITHUB_TOKEN") or os.getenv("GH_TOKEN")
        self.api_base = "https://api.github.com"
        self.cache: Dict[str, Any] = {}
        self.rate_limit: Dict[str, Optional[str]] = {
            "limit": None,
            "remaining": None,
            "reset": None,
        }

    @property
    def authenticated(self) -> bool:
        return bool(self.token)

    def _headers(self) -> Dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "developer-career-intelligence-system",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def _make_url(self, path: str, params: Optional[Dict[str, Any]] = None) -> str:
        url = path if path.startswith("http") else f"{self.api_base}{path}"
        if params:
            url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        return url

    async def get_json(self, path: str, params: Optional[Dict[str, Any]] = None) -> Any:
        url = self._make_url(path, params)
        return await asyncio.to_thread(self._request_json, url)

    def _request_json(self, url: str) -> Any:
        if url in self.cache:
            return self.cache[url]
        request = urllib.request.Request(url, headers=self._headers())
        try:
            with urllib.request.urlopen(request, timeout=25) as response:
                self.rate_limit = {
                    "limit": response.headers.get("X-RateLimit-Limit"),
                    "remaining": response.headers.get("X-RateLimit-Remaining"),
                    "reset": response.headers.get("X-RateLimit-Reset"),
                }
                body = response.read().decode("utf-8", errors="replace")
                data = json.loads(body) if body else None
                self.cache[url] = data
                return data
        except urllib.error.HTTPError as exc:
            message = exc.reason
            try:
                error_body = exc.read().decode("utf-8", errors="replace")
                parsed = json.loads(error_body)
                message = parsed.get("message", message)
            except Exception:
                pass
            raise GitHubAPIError(f"GitHub API {exc.code}: {message}") from exc
        except urllib.error.URLError as exc:
            raise GitHubAPIError(f"GitHub API network error: {exc.reason}") from exc

    async def list_user_repos(self, username: str, max_repos: int = 50) -> List[Dict[str, Any]]:
        repos: List[Dict[str, Any]] = []
        page = 1
        while len(repos) < max_repos:
            batch = await self.get_json(
                f"/users/{urllib.parse.quote(username)}/repos",
                {
                    "per_page": min(100, max_repos - len(repos)),
                    "page": page,
                    "sort": "updated",
                    "direction": "desc",
                    "type": "owner",
                },
            )
            if not isinstance(batch, list) or not batch:
                break
            repos.extend(batch)
            if len(batch) < 100:
                break
            page += 1
        return repos[:max_repos]

    async def get_user(self, username: str) -> Dict[str, Any]:
        return await self.get_json(f"/users/{urllib.parse.quote(username)}")

    async def get_repo(self, owner: str, repo: str) -> Dict[str, Any]:
        return await self.get_json(
            f"/repos/{urllib.parse.quote(owner)}/{urllib.parse.quote(repo)}"
        )

    async def get_tree(self, owner: str, repo: str, branch: str) -> Dict[str, Any]:
        branch_ref = urllib.parse.quote(branch, safe="")
        return await self.get_json(
            f"/repos/{urllib.parse.quote(owner)}/{urllib.parse.quote(repo)}/git/trees/{branch_ref}",
            {"recursive": "1"},
        )

    async def get_file_text(self, owner: str, repo: str, path: str, branch: str) -> Optional[str]:
        encoded_path = urllib.parse.quote(path, safe="/")
        data = await self.get_json(
            f"/repos/{urllib.parse.quote(owner)}/{urllib.parse.quote(repo)}/contents/{encoded_path}",
            {"ref": branch},
        )
        if not isinstance(data, dict):
            return None
        content = data.get("content")
        encoding = data.get("encoding")
        if not content or encoding != "base64":
            return None
        try:
            raw = base64.b64decode(content, validate=False)
            return raw.decode("utf-8", errors="replace")
        except Exception:
            return None

    async def get_commits(self, owner: str, repo: str, username: Optional[str]) -> List[Dict[str, Any]]:
        params: Dict[str, Any] = {"per_page": 30}
        if username:
            params["author"] = username
        data = await self.get_json(
            f"/repos/{urllib.parse.quote(owner)}/{urllib.parse.quote(repo)}/commits",
            params,
        )
        return data if isinstance(data, list) else []


async def gather_limited(
    items: Sequence[Any],
    limit: int,
    worker: Callable[[Any], Awaitable[Any]],
) -> List[Any]:
    semaphore = asyncio.Semaphore(limit)

    async def guarded(item: Any) -> Any:
        async with semaphore:
            try:
                return await worker(item)
            except Exception as exc:
                return exc

    return await asyncio.gather(*(guarded(item) for item in items))


async def analyze_github_profile(payload: Dict[str, Any]) -> Dict[str, Any]:
    client = GitHubClient()
    username = (payload.get("githubUsername") or payload.get("github_username") or "").strip()
    repo_refs = split_lines(payload.get("repositoryUrls") or payload.get("repository_urls"))
    max_repos = int(payload.get("maxRepositories") or payload.get("max_repositories") or 50)
    max_repos = max(1, min(50, max_repos))
    warnings: List[str] = []

    profile: Optional[Dict[str, Any]] = None
    repos_by_full_name: Dict[str, Dict[str, Any]] = {}

    if username:
        profile = await client.get_user(username)
        for repo in await client.list_user_repos(username, max_repos=max_repos):
            repos_by_full_name[repo["full_name"].lower()] = repo

    explicit_refs = [parse_repo_reference(item) for item in repo_refs]
    explicit_refs = [item for item in explicit_refs if item]
    for owner, repo_name in explicit_refs:
        try:
            repo = await client.get_repo(owner, repo_name)
            repos_by_full_name[repo["full_name"].lower()] = repo
        except GitHubAPIError as exc:
            warnings.append(f"Could not fetch {owner}/{repo_name}: {exc}")

    repos = list(repos_by_full_name.values())
    repos.sort(key=lambda repo: repo.get("pushed_at") or repo.get("updated_at") or "", reverse=True)
    repos = repos[:max_repos]

    if not repos:
        raise ValueError("No GitHub repositories found. Provide a valid username or GitHub repository URL.")

    if not client.authenticated:
        warnings.append(
            "GitHub is running without GITHUB_TOKEN/GH_TOKEN. Public API rate limits may reduce depth for large profiles."
        )

    tree_limit = max_repos if client.authenticated else min(max_repos, 35)
    if tree_limit < len(repos):
        warnings.append(
            f"Tree analysis was limited to {tree_limit} repositories because unauthenticated GitHub API calls are capped."
        )

    async def fetch_tree(repo: Dict[str, Any]) -> Tuple[str, List[Dict[str, Any]], Optional[str]]:
        owner = repo["owner"]["login"]
        name = repo["name"]
        branch = repo.get("default_branch") or "main"
        try:
            data = await client.get_tree(owner, name, branch)
            tree = data.get("tree", []) if isinstance(data, dict) else []
            blobs = [item for item in tree if item.get("type") == "blob"]
            truncated = bool(data.get("truncated")) if isinstance(data, dict) else False
            warning = "GitHub returned a truncated file tree; scoring may undercount files." if truncated else None
            return repo["full_name"].lower(), blobs, warning
        except GitHubAPIError as exc:
            return repo["full_name"].lower(), [], str(exc)

    tree_results = await gather_limited(repos[:tree_limit], 8, fetch_tree)
    trees: Dict[str, List[Dict[str, Any]]] = {}
    for result in tree_results:
        if isinstance(result, Exception):
            warnings.append(str(result))
            continue
        full_name, blobs, warning = result
        trees[full_name] = blobs
        if warning:
            warnings.append(f"{full_name}: {warning}")

    content_budget = 90 if client.authenticated else 18
    content_targets: List[Tuple[Dict[str, Any], str]] = []
    for repo in repos:
        if content_budget <= 0:
            break
        blobs = trees.get(repo["full_name"].lower(), [])
        selected = select_content_paths(blobs)
        for path in selected[: min(8, content_budget)]:
            content_targets.append((repo, path))
            content_budget -= 1
            if content_budget <= 0:
                break

    async def fetch_content(target: Tuple[Dict[str, Any], str]) -> Tuple[str, str, Optional[str], Optional[str]]:
        repo, path = target
        owner = repo["owner"]["login"]
        branch = repo.get("default_branch") or "main"
        try:
            text = await client.get_file_text(owner, repo["name"], path, branch)
            return repo["full_name"].lower(), path, text, None
        except GitHubAPIError as exc:
            return repo["full_name"].lower(), path, None, str(exc)

    content_by_repo: Dict[str, Dict[str, str]] = defaultdict(dict)
    content_results = await gather_limited(content_targets, 6, fetch_content)
    for result in content_results:
        if isinstance(result, Exception):
            warnings.append(str(result))
            continue
        full_name, path, text, warning = result
        if text:
            content_by_repo[full_name][path] = text
        elif warning and "Not Found" not in warning:
            warnings.append(f"{full_name}/{path}: {warning}")

    commit_targets = repos[: min(20, len(repos))]

    async def fetch_commits(repo: Dict[str, Any]) -> Tuple[str, List[Dict[str, Any]], Optional[str]]:
        owner = repo["owner"]["login"]
        try:
            commits = await client.get_commits(owner, repo["name"], username)
            return repo["full_name"].lower(), commits, None
        except GitHubAPIError as exc:
            return repo["full_name"].lower(), [], str(exc)

    commit_results = await gather_limited(commit_targets, 6, fetch_commits)
    commits_by_repo: Dict[str, List[Dict[str, Any]]] = {}
    for result in commit_results:
        if isinstance(result, Exception):
            warnings.append(str(result))
            continue
        full_name, commits, warning = result
        commits_by_repo[full_name] = commits
        if warning and "empty" not in warning.lower():
            warnings.append(f"{full_name} commits: {warning}")

    repo_analyses = [
        analyze_repository(
            repo,
            trees.get(repo["full_name"].lower(), []),
            content_by_repo.get(repo["full_name"].lower(), {}),
            commits_by_repo.get(repo["full_name"].lower(), []),
        )
        for repo in repos
    ]

    contribution_summary = summarize_commits(commits_by_repo)
    aggregate = aggregate_code_scores(repo_analyses)

    return {
        "profile": normalize_profile(profile, username),
        "repositoriesAnalyzed": len(repo_analyses),
        "repositories": repo_analyses,
        "contributionSummary": contribution_summary,
        "skillScores": aggregate["skillScores"],
        "overallCodeScore": aggregate["overallCodeScore"],
        "criticalIssueCount": aggregate["criticalIssueCount"],
        "feedbackItems": aggregate["feedbackItems"],
        "damagingProjects": aggregate["damagingProjects"],
        "strongestProjects": aggregate["strongestProjects"],
        "rateLimit": client.rate_limit,
        "warnings": warnings[:12],
    }


def normalize_profile(profile: Optional[Dict[str, Any]], username: str) -> Dict[str, Any]:
    if not profile:
        return {"login": username or None}
    return {
        "login": profile.get("login"),
        "name": profile.get("name"),
        "bio": profile.get("bio"),
        "publicRepos": profile.get("public_repos"),
        "followers": profile.get("followers"),
        "following": profile.get("following"),
        "createdAt": profile.get("created_at"),
        "htmlUrl": profile.get("html_url"),
        "avatarUrl": profile.get("avatar_url"),
    }


def select_content_paths(blobs: List[Dict[str, Any]]) -> List[str]:
    paths = [item.get("path", "") for item in blobs if item.get("path")]
    lower_map = {path.lower(): path for path in paths}
    selected: List[str] = []

    priority_names = [
        "readme.md",
        "package.json",
        "pyproject.toml",
        "requirements.txt",
        "requirements-dev.txt",
        "dockerfile",
        "docker-compose.yml",
        "eslint.config.js",
        ".eslintrc.json",
        "jest.config.js",
        "vitest.config.js",
        "pytest.ini",
        "openapi.yaml",
    ]
    for name in priority_names:
        if name in lower_map:
            selected.append(lower_map[name])

    scored_sources: List[Tuple[int, int, str]] = []
    for item in blobs:
        path = item.get("path", "")
        ext = path_ext(path)
        if ext not in SOURCE_EXTS:
            continue
        size = int(item.get("size") or 0)
        if size > 180_000:
            continue
        lower = path.lower()
        score = 0
        if any(hint in lower for hint in SECURITY_HINTS):
            score += 5
        if any(hint in lower for hint in DB_HINTS):
            score += 4
        if any(hint in basename(lower) for hint in ("app", "main", "server", "index", "route", "controller")):
            score += 3
        if "src/" in lower or "app/" in lower:
            score += 1
        scored_sources.append((-score, size, path))
    scored_sources.sort()
    for _, _, path in scored_sources:
        if path not in selected:
            selected.append(path)
        if len(selected) >= 8:
            break
    return selected[:8]


def analyze_repository(
    repo: Dict[str, Any],
    blobs: List[Dict[str, Any]],
    contents: Dict[str, str],
    commits: List[Dict[str, Any]],
) -> Dict[str, Any]:
    paths = [item.get("path", "") for item in blobs if item.get("path")]
    source_files = [path for path in paths if path_ext(path) in SOURCE_EXTS]
    frontend_files = [path for path in paths if path_ext(path) in FRONTEND_EXTS]
    backend_files = [path for path in paths if path_ext(path) in BACKEND_EXTS]
    test_files = [path for path in paths if is_test_path(path)]
    docs = [path for path in paths if is_doc_path(path)]
    ci_files = [path for path in paths if ".github/workflows/" in path or "gitlab-ci" in path.lower()]
    config_files = [path for path in paths if is_config_path(path)]
    source_count = len(source_files)
    test_count = len(test_files)
    dir_names = {part for path in paths for part in dirname_parts(path)}
    root_source_count = len([path for path in source_files if "/" not in path])
    monoliths = [
        item
        for item in blobs
        if path_ext(item.get("path", "")) in SOURCE_EXTS and int(item.get("size") or 0) > 160_000
    ]
    package_text = contents.get("package.json", "")
    readme_text = next(
        (text for path, text in contents.items() if basename(path).lower().startswith("readme")),
        "",
    )
    frameworks = detect_frameworks(paths, contents)
    issue_scan = scan_content_issues(repo, contents)
    feedback = issue_scan["feedback"]

    if source_count >= 4 and test_count == 0:
        feedback.append(
            make_feedback(
                repo,
                "high",
                "Test coverage",
                None,
                None,
                f"{repo['name']} has {source_count} source files and no detected test files.",
                "Add focused unit or integration tests around core behavior before presenting this as production-grade work.",
                "A senior reviewer will treat untested business logic as a delivery risk.",
            )
        )

    readme_quality = score_readme_quality(readme_text, repo)
    if source_count >= 3 and readme_quality < 4:
        feedback.append(
            make_feedback(
                repo,
                "medium",
                "Documentation",
                "README.md" if readme_text else None,
                1 if readme_text else None,
                "The README does not explain the problem, setup, architecture, tests, and tradeoffs clearly enough.",
                "Rewrite it with install steps, screenshots or API examples, design decisions, and known limitations.",
                "Weak docs make otherwise decent code look unfinished to hiring teams.",
            )
        )

    for item in monoliths[:3]:
        feedback.append(
            make_feedback(
                repo,
                "medium",
                "Modularity",
                item.get("path"),
                None,
                f"{item.get('path')} is unusually large ({int(item.get('size') or 0) // 1024} KB).",
                "Split this into cohesive modules with clear boundaries and tests around each extracted unit.",
                "Large files hide coupling and make ownership hard to evaluate.",
            )
        )

    if source_count >= 8 and len(dir_names.intersection(ARCHITECTURE_DIRS)) <= 1:
        feedback.append(
            make_feedback(
                repo,
                "medium",
                "Architecture",
                None,
                None,
                "The repository has meaningful code volume but almost no recognizable architecture directories.",
                "Introduce a predictable structure such as routes/services/models or components/hooks/lib depending on the stack.",
                "Flat structure at this size reads as prototype-level organization.",
            )
        )

    ext_counts = Counter(path_ext(path) for path in source_files)
    language_mix = [
        {"extension": ext or "none", "files": count}
        for ext, count in ext_counts.most_common(8)
    ]
    commit_summary = summarize_repo_commits(commits)
    scores = score_repository(
        repo=repo,
        source_count=source_count,
        frontend_count=len(frontend_files),
        backend_count=len(backend_files),
        test_count=test_count,
        docs_count=len(docs),
        readme_quality=readme_quality,
        ci_count=len(ci_files),
        config_count=len(config_files),
        dir_names=dir_names,
        root_source_count=root_source_count,
        monolith_count=len(monoliths),
        issue_counts=issue_scan["counts"],
        frameworks=frameworks,
        paths=paths,
    )

    feedback = sorted(feedback, key=lambda item: severity_rank(item["severity"]), reverse=True)[:16]

    return {
        "name": repo.get("name"),
        "fullName": repo.get("full_name"),
        "url": repo.get("html_url"),
        "description": repo.get("description"),
        "primaryLanguage": repo.get("language"),
        "stars": repo.get("stargazers_count", 0),
        "forks": repo.get("forks_count", 0),
        "pushedAt": repo.get("pushed_at"),
        "metrics": {
            "sourceFiles": source_count,
            "frontendFiles": len(frontend_files),
            "backendFiles": len(backend_files),
            "testFiles": test_count,
            "docsFiles": len(docs),
            "ciFiles": len(ci_files),
            "configFiles": len(config_files),
            "directories": len(dir_names),
            "sampledFiles": len(contents),
        },
        "frameworks": frameworks,
        "languageMix": language_mix,
        "scores": scores,
        "overallScore": calculate_repo_overall(scores),
        "feedback": feedback,
        "commitSummary": commit_summary,
    }


def is_test_path(path: str) -> bool:
    lower = path.lower()
    base = basename(lower)
    return any(hint in lower for hint in TEST_HINTS) or bool(re.search(r"(\.|_)(test|spec)\.", base))


def is_doc_path(path: str) -> bool:
    lower = path.lower()
    return any(hint in lower for hint in DOC_HINTS) or path_ext(path) in {".md", ".rst", ".adoc"}


def is_config_path(path: str) -> bool:
    base = basename(path).lower()
    return base in {
        "package.json",
        "pyproject.toml",
        "requirements.txt",
        "dockerfile",
        "docker-compose.yml",
        "tsconfig.json",
        "eslint.config.js",
        ".eslintrc",
        ".eslintrc.json",
        "pytest.ini",
        "jest.config.js",
        "vitest.config.js",
    }


def score_readme_quality(readme_text: str, repo: Dict[str, Any]) -> float:
    if not readme_text:
        return 1.0
    lower = readme_text.lower()
    score = 1.5
    score += min(2.0, len(readme_text) / 1200)
    for keyword in ("install", "setup", "usage", "test", "architecture", "api", "screenshot", "demo", "deploy"):
        if keyword in lower:
            score += 0.55
    if repo.get("description") and repo["description"].lower() in lower:
        score += 0.4
    return clamp(score)


def detect_frameworks(paths: List[str], contents: Dict[str, str]) -> List[str]:
    text = "\n".join(contents.values()).lower()
    lower_paths = "\n".join(paths).lower()
    found: List[str] = []
    checks = [
        ("React", ("react", "jsx", "tsx")),
        ("Next.js", ("next.config", "\"next\"", "'next'")),
        ("Vue", ("vue", ".vue")),
        ("Svelte", ("svelte", ".svelte")),
        ("Express", ("express", "app.listen", "router.")),
        ("FastAPI", ("fastapi", "uvicorn")),
        ("Django", ("django", "manage.py")),
        ("Flask", ("flask",)),
        ("Node.js", ("package.json", "node_modules")),
        ("TypeScript", ("tsconfig", ".ts", ".tsx")),
        ("Tailwind", ("tailwind.config", "tailwindcss")),
        ("Prisma", ("prisma", "schema.prisma")),
        ("SQLAlchemy", ("sqlalchemy",)),
        ("Pytest", ("pytest",)),
        ("Jest", ("jest",)),
        ("Playwright", ("playwright",)),
        ("Docker", ("dockerfile", "docker-compose")),
    ]
    haystack = f"{text}\n{lower_paths}"
    for name, needles in checks:
        if any(needle.lower() in haystack for needle in needles):
            found.append(name)
    return sorted(set(found))


def scan_content_issues(repo: Dict[str, Any], contents: Dict[str, str]) -> Dict[str, Any]:
    feedback: List[Dict[str, Any]] = []
    counts: Counter[str] = Counter()
    secret_pattern = re.compile(
        r"(?i)\b(api[_-]?key|secret|token|password|private[_-]?key)\b\s*[:=]\s*['\"][A-Za-z0-9_./+=:-]{12,}['\"]"
    )
    placeholder_pattern = re.compile(r"(?i)(example|sample|dummy|placeholder|changeme|your_|<.*>)")
    for path, text in contents.items():
        ext = path_ext(path)
        lines = text.splitlines()
        duplicate_lines = Counter(
            line.strip()
            for line in lines
            if len(line.strip()) > 55 and not line.strip().startswith(("//", "#", "*"))
        )
        duplicates = [line for line, count in duplicate_lines.items() if count >= 4]
        if duplicates:
            counts["smell"] += 1
            feedback.append(
                make_feedback(
                    repo,
                    "medium",
                    "Code smells",
                    path,
                    None,
                    "This sampled file contains repeated long lines that look copy-pasted.",
                    "Extract the repeated logic into a named function or configuration object and add tests around it.",
                    "Copy-paste makes reviewers question whether the implementation is understood or just assembled.",
                )
            )

        route_like = any(hint in path.lower() for hint in ("route", "controller", "api", "server", "handler"))
        route_reads_input = bool(re.search(r"(req\.body|request\.json|request\.form|request\.args|params|query)", text))
        validates_input = bool(
            re.search(r"(zod|joi|yup|pydantic|marshmallow|cerberus|validate|schema|serializer)", text, re.I)
        )
        if route_like and route_reads_input and not validates_input:
            counts["security"] += 1
            feedback.append(
                make_feedback(
                    repo,
                    "high",
                    "Input validation",
                    path,
                    first_matching_line(lines, r"(req\.body|request\.json|request\.form|request\.args|params|query)"),
                    "Request data is consumed without an obvious validation layer in the sampled route/controller.",
                    "Validate shape, type, range, and authorization at the boundary before business logic runs.",
                    "This is the kind of flaw a production backend reviewer will block.",
                )
            )

        for index, line in enumerate(lines, start=1):
            stripped = line.strip()
            if secret_pattern.search(line) and not placeholder_pattern.search(line):
                counts["security"] += 3
                feedback.append(
                    make_feedback(
                        repo,
                        "critical",
                        "Hardcoded secret",
                        path,
                        index,
                        "A credential-like value appears to be committed directly in source.",
                        "Move secrets into environment variables, rotate the exposed value, and add secret scanning to CI.",
                        "Hardcoded secrets are an immediate hiring-signal problem because they create real operational risk.",
                    )
                )
            if re.search(r"\beval\s*\(", line):
                counts["security"] += 2
                feedback.append(
                    make_feedback(
                        repo,
                        "critical",
                        "Unsafe execution",
                        path,
                        index,
                        "The code uses eval-style dynamic execution.",
                        "Replace eval with a constrained parser, command map, or schema-driven dispatcher.",
                        "This is usually rejected in code review unless it is heavily sandboxed and justified.",
                    )
                )
            if ext in {".js", ".jsx", ".ts", ".tsx"} and re.search(r"\.innerHTML\s*=", line):
                counts["security"] += 1
                feedback.append(
                    make_feedback(
                        repo,
                        "high",
                        "XSS risk",
                        path,
                        index,
                        "The code assigns to innerHTML directly.",
                        "Use safe DOM APIs or sanitize trusted HTML with a reviewed sanitizer.",
                        "Direct HTML injection weakens the frontend security story.",
                    )
                )
            if re.search(r"shell\s*=\s*True", line):
                counts["security"] += 2
                feedback.append(
                    make_feedback(
                        repo,
                        "critical",
                        "Command injection risk",
                        path,
                        index,
                        "A subprocess call enables shell execution.",
                        "Pass arguments as a list and avoid shell=True for user-influenced values.",
                        "This is a serious backend security smell.",
                    )
                )
            if re.search(r"verify\s*=\s*False", line):
                counts["security"] += 1
                feedback.append(
                    make_feedback(
                        repo,
                        "high",
                        "TLS verification disabled",
                        path,
                        index,
                        "TLS certificate verification is disabled.",
                        "Remove verify=False and configure trusted certificates properly.",
                        "Disabling TLS verification is not acceptable in production code.",
                    )
                )
            if re.search(r"select\s+.+\+", line, re.I) or re.search(r"f['\"].*select\s", line, re.I):
                counts["security"] += 1
                feedback.append(
                    make_feedback(
                        repo,
                        "high",
                        "SQL injection risk",
                        path,
                        index,
                        "SQL appears to be assembled with string interpolation or concatenation.",
                        "Use parameterized queries or an ORM query builder with bound variables.",
                        "Unsafe query construction is a backend maturity red flag.",
                    )
                )
            if re.search(r"\bconsole\.log\s*\(", line) and ext in {".js", ".jsx", ".ts", ".tsx"}:
                counts["smell"] += 0.15
            if re.search(r"\b(print)\s*\(", line) and ext == ".py":
                counts["smell"] += 0.08
            if re.search(r"\bTODO\b|\bFIXME\b", line, re.I):
                counts["smell"] += 0.1
            if re.search(r"catch\s*\([^)]*\)\s*{\s*$|except\s+Exception", line):
                counts["smell"] += 0.25
            if len(stripped) > 150:
                counts["smell"] += 0.05

    return {"feedback": feedback[:24], "counts": counts}


def first_matching_line(lines: Sequence[str], pattern: str) -> Optional[int]:
    regex = re.compile(pattern, re.I)
    for index, line in enumerate(lines, start=1):
        if regex.search(line):
            return index
    return None


def make_feedback(
    repo: Dict[str, Any],
    severity: str,
    category: str,
    file_path: Optional[str],
    line: Optional[int],
    issue: str,
    recommendation: str,
    reviewer_signal: str,
) -> Dict[str, Any]:
    return {
        "id": f"{repo.get('full_name', repo.get('name'))}:{category}:{file_path or 'repo'}:{line or 0}:{abs(hash(issue)) % 100000}",
        "severity": severity,
        "category": category,
        "project": repo.get("name"),
        "repository": repo.get("full_name"),
        "file": file_path,
        "line": line,
        "issue": issue,
        "recommendation": recommendation,
        "reviewerSignal": reviewer_signal,
    }


def severity_rank(severity: str) -> int:
    return {"low": 1, "medium": 2, "high": 3, "critical": 4}.get(severity, 0)


def score_repository(
    repo: Dict[str, Any],
    source_count: int,
    frontend_count: int,
    backend_count: int,
    test_count: int,
    docs_count: int,
    readme_quality: float,
    ci_count: int,
    config_count: int,
    dir_names: set,
    root_source_count: int,
    monolith_count: int,
    issue_counts: Counter,
    frameworks: List[str],
    paths: List[str],
) -> Dict[str, float]:
    if source_count == 0:
        return {
            "modularity": 1.5,
            "testCoverage": 1.0,
            "documentation": max(1.0, readme_quality),
            "naming": 5.0,
            "architecture": 1.5,
            "security": 5.0,
            "codeSmells": 4.5,
        }

    architecture_dirs = len(dir_names.intersection(ARCHITECTURE_DIRS))
    has_src = "src" in dir_names or "app" in dir_names
    root_penalty = min(2.2, root_source_count / max(1, source_count) * 3)
    monolith_penalty = min(2.5, monolith_count * 0.8)

    modularity = clamp(
        2.0
        + min(3.0, architecture_dirs * 0.55)
        + (1.2 if has_src else 0)
        + min(1.3, len(dir_names) / 14)
        - root_penalty
        - monolith_penalty
    )

    test_ratio = test_count / max(1, source_count)
    test_coverage = clamp(1.0 + min(6.5, test_ratio * 28) + (0.9 if ci_count else 0) + (0.4 if "Pytest" in frameworks or "Jest" in frameworks else 0))

    documentation = clamp(readme_quality + min(1.8, docs_count * 0.25) + (0.6 if "openapi" in "\n".join(paths).lower() else 0))

    vague_names = sum(1 for path in paths if basename(path).lower() in {"utils.js", "utils.py", "helpers.js", "helpers.py", "misc.js", "common.js"})
    mixed_case_penalty = naming_inconsistency_penalty(paths)
    naming = clamp(8.0 - min(2.2, vague_names * 0.35) - mixed_case_penalty + (0.4 if config_count else 0))

    architecture = clamp(
        2.0
        + min(2.4, architecture_dirs * 0.45)
        + min(1.6, len(frameworks) * 0.25)
        + (1.0 if config_count >= 2 else 0.4 if config_count else 0)
        + (0.7 if ci_count else 0)
        - monolith_penalty
    )

    security = clamp(8.0 - min(6.0, issue_counts.get("security", 0) * 0.85) + (0.3 if any(".env.example" in path.lower() for path in paths) else 0))
    code_smells = clamp(8.0 - min(5.5, issue_counts.get("smell", 0) * 0.28) - monolith_penalty)

    if frontend_count and not backend_count:
        architecture = clamp(architecture + 0.4)
    if backend_count and not frontend_count:
        security = clamp(security + 0.2)

    return {
        "modularity": modularity,
        "testCoverage": test_coverage,
        "documentation": documentation,
        "naming": naming,
        "architecture": architecture,
        "security": security,
        "codeSmells": code_smells,
    }


def naming_inconsistency_penalty(paths: List[str]) -> float:
    bases = [basename(path).split(".", 1)[0] for path in paths if path_ext(path) in SOURCE_EXTS]
    if len(bases) < 5:
        return 0.0
    styles = Counter()
    for base in bases:
        if "-" in base:
            styles["kebab"] += 1
        elif "_" in base:
            styles["snake"] += 1
        elif re.search(r"[a-z][A-Z]", base):
            styles["camel"] += 1
        else:
            styles["plain"] += 1
    active = [count for count in styles.values() if count >= 2]
    return min(1.5, max(0, len(active) - 2) * 0.45)


def calculate_repo_overall(scores: Dict[str, float]) -> float:
    weights = {
        "modularity": 0.16,
        "testCoverage": 0.18,
        "documentation": 0.12,
        "naming": 0.1,
        "architecture": 0.18,
        "security": 0.16,
        "codeSmells": 0.1,
    }
    return clamp(sum(scores[key] * weight for key, weight in weights.items()))


def summarize_repo_commits(commits: List[Dict[str, Any]]) -> Dict[str, Any]:
    dates: List[datetime] = []
    messages: List[str] = []
    for commit in commits:
        commit_data = commit.get("commit") or {}
        author = commit_data.get("author") or {}
        parsed = parse_iso(author.get("date"))
        if parsed:
            dates.append(parsed)
        message = commit_data.get("message") or ""
        if message:
            messages.append(message.splitlines()[0])
    if not dates:
        return {"sampledCommits": 0, "activeDays": 0, "latestCommit": None, "messageQuality": 0}
    active_days = len({date.date().isoformat() for date in dates})
    message_lengths = [len(message) for message in messages]
    message_quality = clamp(1 + min(7, statistics.mean(message_lengths) / 9) if message_lengths else 1)
    return {
        "sampledCommits": len(commits),
        "activeDays": active_days,
        "latestCommit": max(dates).isoformat(),
        "messageQuality": message_quality,
    }


def summarize_commits(commits_by_repo: Dict[str, List[Dict[str, Any]]]) -> Dict[str, Any]:
    all_dates: List[datetime] = []
    by_weekday: Counter[str] = Counter()
    by_hour: Counter[int] = Counter()
    total_messages = 0
    for commits in commits_by_repo.values():
        for commit in commits:
            data = commit.get("commit") or {}
            author = data.get("author") or {}
            parsed = parse_iso(author.get("date"))
            if parsed:
                all_dates.append(parsed)
                by_weekday[parsed.strftime("%a")] += 1
                by_hour[parsed.hour] += 1
            if data.get("message"):
                total_messages += 1
    if not all_dates:
        return {
            "sampledCommits": 0,
            "activeDays": 0,
            "latestCommit": None,
            "weekdayDistribution": [],
            "hourDistribution": [],
        }
    return {
        "sampledCommits": len(all_dates),
        "activeDays": len({date.date().isoformat() for date in all_dates}),
        "latestCommit": max(all_dates).isoformat(),
        "oldestSampledCommit": min(all_dates).isoformat(),
        "weekdayDistribution": [{"day": day, "commits": by_weekday.get(day, 0)} for day in ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]],
        "hourDistribution": [{"hour": hour, "commits": by_hour.get(hour, 0)} for hour in range(24)],
        "messageCount": total_messages,
    }


def aggregate_code_scores(repos: List[Dict[str, Any]]) -> Dict[str, Any]:
    dimensions = ["modularity", "testCoverage", "documentation", "naming", "architecture", "security", "codeSmells"]
    weighted: Dict[str, float] = {}
    total_weight = 0.0
    accum = {dimension: 0.0 for dimension in dimensions}
    for repo in repos:
        metrics = repo.get("metrics", {})
        repo_weight = 1.0 + min(4.0, math.log2(metrics.get("sourceFiles", 0) + 1)) + min(1.5, repo.get("stars", 0) / 20)
        total_weight += repo_weight
        for dimension in dimensions:
            accum[dimension] += repo["scores"].get(dimension, 1.0) * repo_weight
    if not total_weight:
        total_weight = 1.0
    for dimension in dimensions:
        weighted[dimension] = clamp(accum[dimension] / total_weight)

    overall = calculate_repo_overall(weighted)
    feedback_items = [
        item
        for repo in repos
        for item in repo.get("feedback", [])
    ]
    feedback_items.sort(key=lambda item: severity_rank(item["severity"]), reverse=True)
    critical_count = len([item for item in feedback_items if item["severity"] == "critical"])
    damaging = [
        {
            "name": repo["name"],
            "fullName": repo["fullName"],
            "reason": damaging_reason(repo),
            "overallScore": repo["overallScore"],
        }
        for repo in repos
        if damaging_reason(repo)
    ][:8]
    strongest = [
        {
            "name": repo["name"],
            "fullName": repo["fullName"],
            "url": repo["url"],
            "overallScore": repo["overallScore"],
            "evidence": strongest_evidence(repo),
        }
        for repo in sorted(repos, key=lambda item: item["overallScore"], reverse=True)[:5]
    ]
    return {
        "skillScores": weighted,
        "overallCodeScore": overall,
        "criticalIssueCount": critical_count,
        "feedbackItems": feedback_items[:60],
        "damagingProjects": damaging,
        "strongestProjects": strongest,
    }


def damaging_reason(repo: Dict[str, Any]) -> Optional[str]:
    feedback = repo.get("feedback", [])
    critical = [item for item in feedback if item["severity"] == "critical"]
    if critical:
        return f"{len(critical)} critical issue(s), including {critical[0]['category'].lower()}."
    if repo["overallScore"] < 4 and repo.get("metrics", {}).get("sourceFiles", 0) >= 3:
        return "Low score across structure, tests, or documentation; this may weaken the resume story."
    if repo.get("metrics", {}).get("sourceFiles", 0) >= 10 and repo["scores"].get("testCoverage", 0) < 2:
        return "Meaningful code volume with no visible testing evidence."
    return None


def strongest_evidence(repo: Dict[str, Any]) -> str:
    metrics = repo.get("metrics", {})
    frameworks = ", ".join(repo.get("frameworks") or []) or repo.get("primaryLanguage") or "codebase"
    return (
        f"{metrics.get('sourceFiles', 0)} source files, {metrics.get('testFiles', 0)} test files, "
        f"{metrics.get('docsFiles', 0)} docs files; detected {frameworks}."
    )


async def audit_live_urls(urls: List[str]) -> Dict[str, Any]:
    urls = [url.strip() for url in urls if url.strip()]
    if not urls:
        return {"urls": [], "averageScores": {}, "warnings": []}
    results = []
    warnings = []
    for url in urls[:5]:
        try:
            results.append(await audit_one_live_url(url))
        except Exception as exc:
            warnings.append(f"{url}: {exc}")
            results.append(fallback_live_result(url, error=str(exc)))
    dimensions = ["performance", "accessibility", "responsiveness", "interactionFeedback", "animationSmoothness"]
    averages = {}
    for dimension in dimensions:
        values = [item["scores"].get(dimension) for item in results if item.get("scores", {}).get(dimension)]
        averages[dimension] = clamp(statistics.mean(values)) if values else None
    return {"urls": results, "averageScores": averages, "warnings": warnings}


async def audit_one_live_url(url: str) -> Dict[str, Any]:
    normalized = normalize_url(url)
    try:
        from playwright.async_api import async_playwright
    except Exception:
        return await http_live_audit(normalized, "Playwright is not installed; used HTTP/HTML fallback audit.")

    try:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=True)
            page_results = []
            console_errors: List[str] = []
            viewports = [
                {"name": "mobile", "width": 390, "height": 844},
                {"name": "tablet", "width": 768, "height": 1024},
                {"name": "desktop", "width": 1440, "height": 900},
            ]
            for viewport in viewports:
                page = await browser.new_page(viewport={"width": viewport["width"], "height": viewport["height"]})
                page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
                started = time.perf_counter()
                response = await page.goto(normalized, wait_until="networkidle", timeout=30_000)
                elapsed_ms = round((time.perf_counter() - started) * 1000)
                metrics = await page.evaluate(
                    """() => {
                        const nav = performance.getEntriesByType('navigation')[0];
                        const images = Array.from(document.images || []);
                        const controls = Array.from(document.querySelectorAll('button, a, input, textarea, select'));
                        const unlabeledControls = controls.filter((el) => {
                          const text = (el.innerText || el.value || el.getAttribute('aria-label') || el.title || '').trim();
                          return !text && !el.id && el.tagName !== 'INPUT';
                        }).length;
                        const forms = Array.from(document.querySelectorAll('input, textarea, select'));
                        const unlabeledFields = forms.filter((el) => {
                          const id = el.id;
                          const label = id ? document.querySelector(`label[for="${id}"]`) : null;
                          return !label && !el.getAttribute('aria-label') && !el.closest('label');
                        }).length;
                        const hoverable = Array.from(document.querySelectorAll('button, a, [role="button"]')).length;
                        return {
                          loadEventMs: nav ? Math.round(nav.loadEventEnd) : null,
                          domContentLoadedMs: nav ? Math.round(nav.domContentLoadedEventEnd) : null,
                          transferSize: nav ? nav.transferSize : null,
                          horizontalOverflow: document.documentElement.scrollWidth > window.innerWidth + 4,
                          missingAltImages: images.filter((img) => !img.alt).length,
                          imageCount: images.length,
                          unlabeledControls,
                          unlabeledFields,
                          interactiveControls: controls.length,
                          hoverable
                        };
                    }"""
                )
                frame_stats = await page.evaluate(
                    """() => new Promise((resolve) => {
                        const deltas = [];
                        let last = performance.now();
                        let frames = 0;
                        function tick(now) {
                          deltas.push(now - last);
                          last = now;
                          frames += 1;
                          if (frames >= 45) {
                            const avg = deltas.reduce((a, b) => a + b, 0) / deltas.length;
                            const slow = deltas.filter((d) => d > 22).length;
                            resolve({ averageFrameMs: avg, slowFrames: slow, sampledFrames: frames });
                          } else {
                            requestAnimationFrame(tick);
                          }
                        }
                        requestAnimationFrame(tick);
                    })"""
                )
                page_results.append(
                    {
                        "viewport": viewport["name"],
                        "status": response.status if response else None,
                        "elapsedMs": elapsed_ms,
                        "metrics": metrics,
                        "frameStats": frame_stats,
                    }
                )
                await page.close()
            await browser.close()
            return score_playwright_live_result(normalized, page_results, console_errors)
    except Exception as exc:
        return await http_live_audit(
            normalized,
            f"Playwright browser audit failed ({exc}); used HTTP/HTML fallback audit. Run `python -m playwright install chromium` for full checks.",
        )


def normalize_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    if not parsed.scheme:
        return "https://" + url
    return url


def score_playwright_live_result(url: str, page_results: List[Dict[str, Any]], console_errors: List[str]) -> Dict[str, Any]:
    elapsed = [result["elapsedMs"] for result in page_results]
    overflow_count = sum(1 for result in page_results if result["metrics"].get("horizontalOverflow"))
    missing_alt = sum(result["metrics"].get("missingAltImages", 0) for result in page_results)
    unlabeled = sum(result["metrics"].get("unlabeledControls", 0) + result["metrics"].get("unlabeledFields", 0) for result in page_results)
    controls = sum(result["metrics"].get("interactiveControls", 0) for result in page_results)
    slow_frames = sum(result["frameStats"].get("slowFrames", 0) for result in page_results)

    performance = clamp(10 - max(0, statistics.mean(elapsed) - 900) / 450)
    accessibility = clamp(9 - missing_alt * 0.35 - unlabeled * 0.55)
    responsiveness = clamp(9.5 - overflow_count * 2.7)
    interaction = clamp(5.5 + min(2.5, controls / 8) - min(2.5, len(console_errors) * 0.35))
    animation = clamp(9.2 - slow_frames * 0.08)

    findings = []
    if overflow_count:
        findings.append("Horizontal overflow appeared in one or more responsive viewports.")
    if missing_alt:
        findings.append(f"{missing_alt} image instance(s) were missing alt text across sampled viewports.")
    if unlabeled:
        findings.append(f"{unlabeled} form/control instance(s) lacked accessible labels.")
    if console_errors:
        findings.append(f"{len(console_errors)} browser console error(s) were captured.")
    if statistics.mean(elapsed) > 2500:
        findings.append("Average network-idle load time was above 2.5 seconds.")

    return {
        "url": url,
        "mode": "playwright",
        "scores": {
            "performance": performance,
            "accessibility": accessibility,
            "responsiveness": responsiveness,
            "interactionFeedback": interaction,
            "animationSmoothness": animation,
        },
        "viewports": page_results,
        "consoleErrors": console_errors[:10],
        "findings": findings,
    }


async def http_live_audit(url: str, warning: str) -> Dict[str, Any]:
    started = time.perf_counter()

    def fetch() -> Tuple[int, str, Dict[str, str]]:
        request = urllib.request.Request(url, headers={"User-Agent": "developer-career-intelligence-system"})
        with urllib.request.urlopen(request, timeout=20) as response:
            body = response.read(750_000).decode("utf-8", errors="replace")
            return response.status, body, dict(response.headers)

    try:
        status, body, headers = await asyncio.to_thread(fetch)
        elapsed_ms = round((time.perf_counter() - started) * 1000)
    except Exception as exc:
        return fallback_live_result(url, error=f"{warning} HTTP fetch also failed: {exc}")

    lower = body.lower()
    has_viewport = "name=\"viewport\"" in lower or "name='viewport'" in lower
    img_tags = re.findall(r"<img\b[^>]*>", body, re.I)
    missing_alt = len([tag for tag in img_tags if not re.search(r"\balt\s*=", tag, re.I)])
    buttons = re.findall(r"<button\b[^>]*>(.*?)</button>", body, re.I | re.S)
    empty_buttons = len([button for button in buttons if not re.sub(r"<.*?>", "", button).strip()])
    labels = len(re.findall(r"<label\b", body, re.I)) + len(re.findall(r"aria-label\s*=", body, re.I))
    fields = len(re.findall(r"<(input|select|textarea)\b", body, re.I))
    has_loading = bool(re.search(r"(loading|spinner|skeleton|aria-busy)", lower))
    has_error_ui = bool(re.search(r"(error|alert|toast|invalid|aria-live)", lower))

    performance = clamp(10 - max(0, elapsed_ms - 700) / 420)
    accessibility = clamp(7.2 + (1 if has_viewport else -1.2) - missing_alt * 0.45 - max(0, fields - labels) * 0.35 - empty_buttons * 0.5)
    responsiveness = clamp(8.5 if has_viewport else 5.2)
    interaction = clamp(4.8 + (1.2 if has_loading else 0) + (1.2 if has_error_ui else 0) + min(1.0, len(buttons) / 8))
    animation = 6.0

    findings = []
    if not has_viewport:
        findings.append("No viewport meta tag was detected, which usually hurts mobile responsiveness.")
    if missing_alt:
        findings.append(f"{missing_alt} image tag(s) were missing alt text.")
    if fields > labels:
        findings.append(f"{fields - labels} form field(s) may not have accessible labels.")
    if not has_loading:
        findings.append("No obvious loading state pattern was detected in the static HTML sample.")
    if not has_error_ui:
        findings.append("No obvious error feedback pattern was detected in the static HTML sample.")

    return {
        "url": url,
        "mode": "http-fallback",
        "warning": warning,
        "status": status,
        "headers": {"contentType": headers.get("Content-Type"), "contentLength": headers.get("Content-Length")},
        "elapsedMs": elapsed_ms,
        "scores": {
            "performance": performance,
            "accessibility": accessibility,
            "responsiveness": responsiveness,
            "interactionFeedback": interaction,
            "animationSmoothness": animation,
        },
        "findings": findings,
    }


def fallback_live_result(url: str, error: str) -> Dict[str, Any]:
    return {
        "url": url,
        "mode": "failed",
        "error": error,
        "scores": {
            "performance": 1,
            "accessibility": 1,
            "responsiveness": 1,
            "interactionFeedback": 1,
            "animationSmoothness": 1,
        },
        "findings": [error],
    }


async def fetch_market_signals(target_role: str, location: str) -> Dict[str, Any]:
    sources = []
    warnings = []
    query = target_role.replace("-", " ")

    async def fetch_configured(name: str, url_env: str, key_env: str) -> Optional[Dict[str, Any]]:
        url = os.getenv(url_env)
        if not url:
            return None
        key = os.getenv(key_env)
        params = urllib.parse.urlencode({"q": query, "location": location or "remote"})
        separator = "&" if "?" in url else "?"
        request_url = f"{url}{separator}{params}"

        def fetch() -> Dict[str, Any]:
            headers = {"User-Agent": "developer-career-intelligence-system"}
            if key:
                headers["Authorization"] = f"Bearer {key}"
            request = urllib.request.Request(request_url, headers=headers)
            with urllib.request.urlopen(request, timeout=18) as response:
                return json.loads(response.read().decode("utf-8", errors="replace"))

        try:
            data = await asyncio.to_thread(fetch)
            return {"source": name, "data": data}
        except Exception as exc:
            warnings.append(f"{name} job API failed: {exc}")
            return None

    for source in [
        await fetch_configured("LinkedIn", "LINKEDIN_API_URL", "LINKEDIN_API_KEY"),
        await fetch_configured("Indeed", "INDEED_API_URL", "INDEED_API_KEY"),
    ]:
        if source:
            sources.append(source)

    adzuna_id = os.getenv("ADZUNA_APP_ID")
    adzuna_key = os.getenv("ADZUNA_APP_KEY")
    if adzuna_id and adzuna_key:
        country = os.getenv("ADZUNA_COUNTRY", "us")
        url = f"https://api.adzuna.com/v1/api/jobs/{country}/search/1"
        params = urllib.parse.urlencode(
            {
                "app_id": adzuna_id,
                "app_key": adzuna_key,
                "results_per_page": 25,
                "what": query,
                "where": location or "remote",
                "content-type": "application/json",
            }
        )

        def fetch_adzuna() -> Dict[str, Any]:
            with urllib.request.urlopen(f"{url}?{params}", timeout=18) as response:
                return json.loads(response.read().decode("utf-8", errors="replace"))

        try:
            sources.append({"source": "Adzuna", "data": await asyncio.to_thread(fetch_adzuna)})
        except Exception as exc:
            warnings.append(f"Adzuna job API failed: {exc}")

    return {"sources": sources, "warnings": warnings}


async def build_market_comparison(
    target_role: str,
    location: str,
    years_experience: float,
    code_scores: Dict[str, float],
    live_scores: Dict[str, Any],
) -> Dict[str, Any]:
    market_signals = await fetch_market_signals(target_role, location)
    overall = weighted_role_score(target_role, code_scores, live_scores)
    demonstrated_level = demonstrated_level_from_score(overall)
    roles = match_roles(code_scores, live_scores, overall)
    percentile = estimate_percentile(overall, years_experience)
    interview_success = estimate_interview_success(overall, code_scores, live_scores)
    gaps = skill_gaps_for_next_bracket(demonstrated_level, code_scores, live_scores)
    companies = target_companies(location, demonstrated_level, target_role, overall)
    extracted_skills = extract_market_skills(market_signals)

    if extracted_skills:
        gaps = merge_market_skill_gaps(gaps, extracted_skills, code_scores)

    warnings = market_signals["warnings"]
    if not market_signals["sources"]:
        warnings.append(
            "LinkedIn/Indeed official API access was not configured; market comparison used the built-in benchmark model. Set LINKEDIN_API_URL or INDEED_API_URL to use licensed job feeds."
        )

    return {
        "targetRole": target_role,
        "location": location or "remote",
        "overallWeightedScore": overall,
        "demonstratedLevel": demonstrated_level,
        "qualifiedRolesToday": roles,
        "percentileAmongComparableExperience": percentile,
        "estimatedInterviewSuccessRate": interview_success,
        "nextBracketGaps": gaps[:10],
        "realisticCompanyTargets": companies,
        "marketSignals": {
            "sourcesUsed": [source["source"] for source in market_signals["sources"]] or ["built-in-benchmark"],
            "topSkillsFromPostings": extracted_skills[:12],
        },
        "warnings": warnings,
    }


def weighted_role_score(target_role: str, code_scores: Dict[str, float], live_scores: Dict[str, Any]) -> float:
    live_average = live_scores.get("averageScores") or {}
    frontend_live = statistics.mean(
        [value for value in live_average.values() if isinstance(value, (int, float))]
    ) if live_average else code_scores.get("architecture", 1)
    role = (target_role or "fullstack").lower()
    if "front" in role:
        weights = {
            "modularity": 0.14,
            "testCoverage": 0.15,
            "documentation": 0.08,
            "naming": 0.1,
            "architecture": 0.14,
            "security": 0.11,
            "codeSmells": 0.08,
        }
        live_weight = 0.2
    elif "back" in role:
        weights = {
            "modularity": 0.16,
            "testCoverage": 0.18,
            "documentation": 0.08,
            "naming": 0.08,
            "architecture": 0.2,
            "security": 0.2,
            "codeSmells": 0.1,
        }
        live_weight = 0.0
    else:
        weights = {
            "modularity": 0.15,
            "testCoverage": 0.17,
            "documentation": 0.09,
            "naming": 0.09,
            "architecture": 0.18,
            "security": 0.16,
            "codeSmells": 0.1,
        }
        live_weight = 0.06
    score = sum(code_scores.get(key, 1) * weight for key, weight in weights.items())
    score += frontend_live * live_weight
    return clamp(score)


def demonstrated_level_from_score(score: float) -> str:
    if score >= 8.4:
        return "staff-ready"
    if score >= 7.2:
        return "senior"
    if score >= 5.6:
        return "mid-level"
    if score >= 3.8:
        return "junior"
    return "entry-level"


def match_roles(code_scores: Dict[str, float], live_scores: Dict[str, Any], overall: float) -> List[Dict[str, Any]]:
    live_average = live_scores.get("averageScores") or {}
    frontend_live = statistics.mean([value for value in live_average.values() if isinstance(value, (int, float))]) if live_average else 5.0
    benchmarks = [
        ("Junior Frontend Developer", 3.8, {"modularity": 3.5, "testCoverage": 2.0, "documentation": 3.0}, frontend_live >= 4.2),
        ("Junior Backend Developer", 4.0, {"architecture": 3.5, "security": 4.0, "testCoverage": 2.5}, True),
        ("Full-Stack Developer I", 4.8, {"modularity": 4.5, "architecture": 4.2, "security": 4.4}, frontend_live >= 4.0),
        ("Mid-Level Frontend Engineer", 5.8, {"modularity": 5.5, "testCoverage": 4.2, "architecture": 5.0}, frontend_live >= 5.8),
        ("Mid-Level Backend Engineer", 6.0, {"architecture": 5.8, "security": 6.0, "testCoverage": 4.8}, True),
        ("Senior Product Engineer", 7.4, {"architecture": 7.0, "security": 6.8, "testCoverage": 6.2}, frontend_live >= 6.4),
        ("Staff Engineer Track", 8.5, {"architecture": 8.3, "testCoverage": 7.4, "documentation": 7.0}, True),
    ]
    roles = []
    for title, min_score, requirements, live_ok in benchmarks:
        misses = [
            f"{dimension} needs {threshold}+"
            for dimension, threshold in requirements.items()
            if code_scores.get(dimension, 1) < threshold
        ]
        qualified = overall >= min_score and not misses and live_ok
        confidence = clamp(5 + (overall - min_score) * 1.2 - len(misses) * 0.8)
        roles.append(
            {
                "title": title,
                "qualified": qualified,
                "confidence": confidence,
                "why": "Evidence meets the benchmark." if qualified else "; ".join(misses or ["live application evidence is below benchmark", f"overall needs {min_score}+"][:1]),
            }
        )
    return roles


def estimate_percentile(overall: float, years: float) -> int:
    expected = 3.8 + min(4.2, max(0, years) * 0.55)
    delta = overall - expected
    percentile = 50 + int(delta * 12)
    return max(5, min(95, percentile))


def estimate_interview_success(overall: float, code_scores: Dict[str, float], live_scores: Dict[str, Any]) -> int:
    floor_penalty = max(0, 5 - min(code_scores.values())) * 4
    critical_bonus = max(0, overall - 5) * 7
    probability = 28 + critical_bonus - floor_penalty
    return max(5, min(88, round(probability)))


def skill_gaps_for_next_bracket(level: str, code_scores: Dict[str, float], live_scores: Dict[str, Any]) -> List[Dict[str, Any]]:
    targets = {
        "entry-level": 4.2,
        "junior": 5.8,
        "mid-level": 7.2,
        "senior": 8.4,
        "staff-ready": 9.2,
    }
    target = targets.get(level, 6.0)
    gaps = []
    labels = {
        "modularity": "Modularity and separation of concerns",
        "testCoverage": "Automated test coverage",
        "documentation": "Technical documentation",
        "naming": "Naming consistency",
        "architecture": "Architecture and abstraction",
        "security": "Security practices",
        "codeSmells": "Code smell reduction",
    }
    for dimension, score in sorted(code_scores.items(), key=lambda item: item[1]):
        if score < target:
            gaps.append(
                {
                    "skill": labels.get(dimension, dimension),
                    "currentScore": score,
                    "targetScore": target,
                    "action": action_for_dimension(dimension),
                }
            )
    live_average = live_scores.get("averageScores") or {}
    for dimension, score in live_average.items():
        if isinstance(score, (int, float)) and score < target:
            gaps.append(
                {
                    "skill": live_label(dimension),
                    "currentScore": score,
                    "targetScore": target,
                    "action": live_action_for_dimension(dimension),
                }
            )
    return sorted(gaps, key=lambda item: item["currentScore"])


def action_for_dimension(dimension: str) -> str:
    return {
        "modularity": "Split the largest project into cohesive services/components and publish the refactor as a visible PR.",
        "testCoverage": "Add tests for the highest-risk flows first, then wire them into CI.",
        "documentation": "Rewrite READMEs with setup, architecture, API examples, screenshots, tests, and tradeoffs.",
        "naming": "Standardize file/function names around one convention and remove vague utility buckets.",
        "architecture": "Introduce explicit boundaries: routes/controllers, services, models, adapters, or components/hooks/lib.",
        "security": "Remove hardcoded secrets, validate inputs, parameterize queries, and document auth/session decisions.",
        "codeSmells": "Extract duplicated logic, replace broad catches, remove debug logs, and shrink monolithic files.",
    }.get(dimension, "Create a measurable improvement task and verify it with tests.")


def live_label(dimension: str) -> str:
    return {
        "performance": "Live app performance",
        "accessibility": "Accessibility",
        "responsiveness": "Responsive layout",
        "interactionFeedback": "Interaction feedback",
        "animationSmoothness": "Animation smoothness",
    }.get(dimension, dimension)


def live_action_for_dimension(dimension: str) -> str:
    return {
        "performance": "Measure web vitals, remove blocking assets, and document before/after load timings.",
        "accessibility": "Fix labels, alt text, focus states, keyboard navigation, and semantic landmarks.",
        "responsiveness": "Test mobile/tablet/desktop widths and remove horizontal overflow.",
        "interactionFeedback": "Add hover, disabled, loading, empty, and error states to important controls.",
        "animationSmoothness": "Reduce layout thrash and keep visual transitions transform/opacity-based.",
    }.get(dimension, "Improve and re-audit the live application.")


def extract_market_skills(market_signals: Dict[str, Any]) -> List[Dict[str, Any]]:
    keywords = [
        "react",
        "typescript",
        "node",
        "python",
        "fastapi",
        "django",
        "aws",
        "docker",
        "kubernetes",
        "sql",
        "postgres",
        "testing",
        "jest",
        "pytest",
        "playwright",
        "accessibility",
        "security",
        "ci/cd",
    ]
    text_parts = []
    for source in market_signals.get("sources", []):
        text_parts.append(json.dumps(source.get("data", ""))[:120_000].lower())
    haystack = "\n".join(text_parts)
    counts = Counter()
    for keyword in keywords:
        counts[keyword] = haystack.count(keyword)
    return [
        {"skill": skill, "mentions": mentions}
        for skill, mentions in counts.most_common()
        if mentions > 0
    ]


def merge_market_skill_gaps(
    gaps: List[Dict[str, Any]],
    extracted_skills: List[Dict[str, Any]],
    code_scores: Dict[str, float],
) -> List[Dict[str, Any]]:
    existing = {gap["skill"].lower() for gap in gaps}
    for item in extracted_skills[:8]:
        skill = item["skill"]
        if skill in existing:
            continue
        if skill in {"testing", "jest", "pytest", "playwright"} and code_scores.get("testCoverage", 1) < 6:
            gaps.append(
                {
                    "skill": f"Market demand: {skill}",
                    "currentScore": code_scores.get("testCoverage", 1),
                    "targetScore": 6.5,
                    "action": "Add visible automated tests matching the tools named in current postings.",
                }
            )
        if skill in {"security", "sql", "postgres"} and code_scores.get("security", 1) < 6:
            gaps.append(
                {
                    "skill": f"Market demand: {skill}",
                    "currentScore": code_scores.get("security", 1),
                    "targetScore": 6.5,
                    "action": "Show secure data handling, validation, migrations, and parameterized persistence.",
                }
            )
    return gaps


def target_companies(location: str, level: str, target_role: str, overall: float) -> List[Dict[str, Any]]:
    location_lower = (location or "").lower()
    if any(term in location_lower for term in ("india", "bangalore", "bengaluru", "hyderabad", "pune", "delhi", "mumbai")):
        base = ["Zoho", "Freshworks", "Thoughtworks", "Nagarro", "EPAM", "Accenture", "Tata Consultancy Services", "Infosys"]
    elif not location_lower or any(term in location_lower for term in ("remote", "worldwide")):
        base = ["GitLab", "Automattic", "Canonical", "Elastic", "Toptal", "EPAM", "Globant", "BairesDev"]
    else:
        base = ["Capital One", "JPMorgan Chase", "Walmart Global Tech", "IBM", "Accenture", "EPAM", "Thoughtworks", "Slalom"]
    fit_band = "stretch" if overall < 5.7 else "realistic" if overall < 7.5 else "strong"
    return [
        {
            "company": company,
            "fit": fit_band,
            "roleType": realistic_role_title(level, target_role),
            "why": company_fit_reason(company, level, target_role),
        }
        for company in base[:8]
    ]


def realistic_role_title(level: str, target_role: str) -> str:
    role = "Frontend" if "front" in target_role.lower() else "Backend" if "back" in target_role.lower() else "Full-Stack"
    if level in {"entry-level", "junior"}:
        return f"Junior {role} Developer"
    if level == "mid-level":
        return f"{role} Engineer"
    if level == "senior":
        return f"Senior {role} Engineer"
    return f"Lead/Staff-adjacent {role} Engineer"


def company_fit_reason(company: str, level: str, target_role: str) -> str:
    if company in {"Thoughtworks", "EPAM", "Accenture", "Nagarro", "Globant"}:
        return "Consulting teams often value clear project evidence, testing habits, and readable architecture."
    if company in {"GitLab", "Automattic", "Canonical", "Elastic"}:
        return "Remote-first engineering teams expect strong written documentation and async-ready project history."
    if company in {"Zoho", "Freshworks"}:
        return "Product teams here reward practical full-stack delivery and maintainable feature work."
    return "Large engineering organizations screen for reliable fundamentals, tests, and production judgment."


def build_roadmap(
    github: Dict[str, Any],
    live: Dict[str, Any],
    market: Dict[str, Any],
) -> Dict[str, Any]:
    gaps = market.get("nextBracketGaps", [])
    feedback = github.get("feedbackItems", [])
    damaging = github.get("damagingProjects", [])
    strongest = github.get("strongestProjects", [])
    weeks = []
    focus_queue = gaps[:6] or [
        {"skill": "Portfolio evidence", "action": "Improve the strongest repository with tests, documentation, and a live demo."}
    ]
    for week in range(1, 13):
        focus = focus_queue[(week - 1) % len(focus_queue)]
        related_feedback = feedback[(week - 1) % len(feedback)] if feedback else None
        milestone = roadmap_milestone(week, focus, related_feedback, strongest)
        weeks.append(milestone)
    return {
        "strategy": "Fix evidence quality before adding new claims. The roadmap attacks the lowest scores first, then packages the strongest projects for hiring review.",
        "projectsToLead": strongest[:3],
        "projectsToRemoveOrRepair": damaging[:5],
        "weeks": weeks,
    }


def roadmap_milestone(
    week: int,
    focus: Dict[str, Any],
    feedback: Optional[Dict[str, Any]],
    strongest: List[Dict[str, Any]],
) -> Dict[str, Any]:
    project = None
    if feedback:
        project = feedback.get("project")
    elif strongest:
        project = strongest[0].get("name")
    phases = {
        range(1, 3): "Triage and baseline",
        range(3, 6): "Repair fundamentals",
        range(6, 9): "Prove production readiness",
        range(9, 12): "Package hiring evidence",
        range(12, 13): "Final audit and resume alignment",
    }
    phase = next(label for weeks, label in phases.items() if week in weeks)
    measurable = "Re-run the audit and improve this score by at least 0.5 points."
    if feedback and feedback.get("file"):
        measurable = f"Open a PR touching {feedback['file']} and include before/after evidence."
    if week in {4, 8, 12}:
        measurable = "Publish a short changelog entry with screenshots, test output, and tradeoffs."
    return {
        "week": week,
        "phase": phase,
        "focus": focus.get("skill", "Evidence quality"),
        "project": project,
        "goal": focus.get("action", "Create concrete proof of the skill."),
        "measurableMilestone": measurable,
    }


def rewrite_resume_from_audit(audit: Dict[str, Any]) -> Dict[str, Any]:
    github = audit.get("github", {})
    repos = github.get("repositories", [])
    strongest = github.get("strongestProjects", [])
    scores = github.get("skillScores", {})
    bullets = []
    for project in strongest[:4]:
        repo = next((item for item in repos if item.get("fullName") == project.get("fullName")), None)
        if not repo:
            continue
        metrics = repo.get("metrics", {})
        frameworks = repo.get("frameworks") or [repo.get("primaryLanguage") or "application code"]
        bullet = (
            f"Built and maintained {repo['name']} using {', '.join(frameworks[:4])}, with "
            f"{metrics.get('sourceFiles', 0)} source files, {metrics.get('testFiles', 0)} test files, "
            f"and documented setup/architecture evidence scored {repo['scores'].get('documentation', 1)}/10."
        )
        bullets.append(
            {
                "project": repo["name"],
                "bullet": bullet,
                "evidence": project.get("evidence"),
            }
        )

    if scores:
        top_dimensions = sorted(scores.items(), key=lambda item: item[1], reverse=True)[:3]
        bullets.append(
            {
                "project": "Profile-wide evidence",
                "bullet": "Demonstrated strongest evidence in "
                + ", ".join(f"{label_for_score(key)} ({value}/10)" for key, value in top_dimensions)
                + " across the audited GitHub portfolio.",
                "evidence": "Generated from aggregate repository scores.",
            }
        )

    omissions = []
    for project in github.get("damagingProjects", [])[:5]:
        omissions.append(
            {
                "project": project["name"],
                "reason": project["reason"],
                "resumeAction": "Remove from featured projects or repair before using it as seniority evidence.",
            }
        )

    return {
        "headline": resume_headline(audit),
        "bullets": bullets,
        "claimsToAvoid": claims_to_avoid(scores),
        "projectsToOmitOrRepair": omissions,
    }


def label_for_score(key: str) -> str:
    return {
        "modularity": "modularity",
        "testCoverage": "testing",
        "documentation": "documentation",
        "naming": "naming",
        "architecture": "architecture",
        "security": "security",
        "codeSmells": "maintainability",
    }.get(key, key)


def resume_headline(audit: Dict[str, Any]) -> str:
    market = audit.get("marketComparison", {})
    level = market.get("demonstratedLevel", "developer")
    role = market.get("targetRole", "software")
    return f"{level.title()} {role.replace('-', ' ').title()} candidate with evidence-backed project work"


def claims_to_avoid(scores: Dict[str, float]) -> List[str]:
    avoid = []
    if scores.get("testCoverage", 10) < 5:
        avoid.append("Do not claim strong testing or TDD until the repos show meaningful test coverage.")
    if scores.get("architecture", 10) < 5.5:
        avoid.append("Do not claim senior architecture ownership until project boundaries and tradeoffs are visible.")
    if scores.get("security", 10) < 6:
        avoid.append("Do not claim secure backend expertise until validation, secrets, auth, and data handling are repaired.")
    if scores.get("documentation", 10) < 5:
        avoid.append("Do not claim production readiness without READMEs, setup steps, and operational notes.")
    return avoid


async def run_full_audit(
    payload: Dict[str, Any],
    progress: Optional[Callable[[int, str], Awaitable[None]]] = None,
) -> Dict[str, Any]:
    async def mark(percent: int, message: str) -> None:
        if progress:
            await progress(percent, message)

    started = time.perf_counter()
    await mark(8, "Fetching GitHub profile and repository metadata")
    github = await analyze_github_profile(payload)

    await mark(58, "Auditing live application URLs")
    live_urls = split_lines(payload.get("liveUrls") or payload.get("live_urls"))
    live = await audit_live_urls(live_urls)

    target_role = payload.get("targetRole") or payload.get("target_role") or "fullstack"
    location = payload.get("location") or "remote"
    years_experience = float(payload.get("yearsExperience") or payload.get("years_experience") or 0)

    await mark(72, "Comparing evidence against market benchmarks")
    market = await build_market_comparison(
        target_role=target_role,
        location=location,
        years_experience=years_experience,
        code_scores=github["skillScores"],
        live_scores=live,
    )

    claimed_level = (payload.get("claimedLevel") or payload.get("claimed_level") or "not specified").strip()
    demonstrated = market["demonstratedLevel"]
    honesty_gap = compare_claimed_to_demonstrated(claimed_level, demonstrated)

    await mark(84, "Building 90-day roadmap and resume rewrite")
    audit = {
        "id": payload.get("auditId"),
        "status": "complete",
        "createdAt": payload.get("createdAt") or now_iso(),
        "completedAt": now_iso(),
        "elapsedSeconds": round(time.perf_counter() - started, 2),
        "input": {
            "githubUsername": payload.get("githubUsername") or payload.get("github_username"),
            "repositoryUrls": split_lines(payload.get("repositoryUrls") or payload.get("repository_urls")),
            "liveUrls": live_urls,
            "claimedLevel": claimed_level,
            "targetRole": target_role,
            "yearsExperience": years_experience,
            "location": location,
        },
        "summary": {
            "claimedLevel": claimed_level,
            "demonstratedLevel": demonstrated,
            "honestyGap": honesty_gap,
            "overallScore": market["overallWeightedScore"],
            "criticalIssueCount": github["criticalIssueCount"],
            "repositoriesAnalyzed": github["repositoriesAnalyzed"],
            "interviewSuccessRate": market["estimatedInterviewSuccessRate"],
            "percentile": market["percentileAmongComparableExperience"],
        },
        "github": github,
        "liveAudit": live,
        "marketComparison": market,
    }
    audit["roadmap"] = build_roadmap(github, live, market)
    audit["resumeRewrite"] = rewrite_resume_from_audit(audit)
    await mark(100, "Audit complete")
    return audit


def compare_claimed_to_demonstrated(claimed: str, demonstrated: str) -> Dict[str, Any]:
    rank = {
        "entry-level": 1,
        "junior": 2,
        "mid": 3,
        "mid-level": 3,
        "senior": 4,
        "staff": 5,
        "staff-ready": 5,
        "principal": 5,
    }
    claimed_key = "not specified"
    claimed_lower = (claimed or "").lower()
    for key in rank:
        if key in claimed_lower:
            claimed_key = key
            break
    if claimed_key == "not specified":
        return {
            "direction": "unclaimed",
            "message": "No claimed level was supplied, so the audit reports demonstrated level only.",
        }
    delta = rank.get(claimed_key, 0) - rank.get(demonstrated, 0)
    if delta >= 2:
        direction = "overstated"
        message = f"Claimed level appears materially overstated: claimed {claimed}, evidence reads as {demonstrated}."
    elif delta == 1:
        direction = "slightly overstated"
        message = f"Claimed level is slightly ahead of visible evidence: claimed {claimed}, evidence reads as {demonstrated}."
    elif delta <= -1:
        direction = "understated"
        message = f"Visible evidence is stronger than the claimed level: claimed {claimed}, evidence reads as {demonstrated}."
    else:
        direction = "aligned"
        message = f"Claimed level and demonstrated level are broadly aligned at {demonstrated}."
    return {"direction": direction, "message": message}
