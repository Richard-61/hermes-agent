"""
Skill Matcher for Hermes Agent

Fast keyword+file_extension based skill matching to avoid full-scanning 451+ SKILL.md files.
Matches task prompts against pre-extracted skill keywords and file extension preferences.
"""

import json
import logging
import re
from pathlib import Path
from typing import List, Dict, Tuple, Optional

from hermes_constants import get_hermes_home

logger = logging.getLogger(__name__)

# Common file extension to domain mapping
EXTENSION_DOMAINS = {
    # Code
    '.py': ['python', 'django', 'flask', 'fastapi', 'data-science', 'ml', 'testing'],
    '.js': ['javascript', 'node', 'react', 'frontend', 'web'],
    '.ts': ['typescript', 'javascript', 'node', 'react', 'frontend', 'web'],
    '.jsx': ['react', 'javascript', 'frontend'],
    '.tsx': ['react', 'typescript', 'frontend'],
    '.go': ['golang', 'backend'],
    '.java': ['java', 'spring', 'backend'],
    '.rb': ['ruby', 'rails', 'backend'],
    '.rs': ['rust', 'systems'],
    '.cpp': ['cpp', 'c++', 'systems'],
    '.c': ['c', 'systems'],
    '.cs': ['csharp', 'dotnet'],
    '.php': ['php', 'laravel', 'web'],
    '.swift': ['swift', 'ios', 'apple'],
    '.kt': ['kotlin', 'android'],
    '.scala': ['scala', 'spark', 'big-data'],
    '.sh': ['bash', 'shell', 'devops', 'scripting'],
    '.ps1': ['powershell', 'windows'],

    # Config & Data
    '.json': ['json', 'config', 'data'],
    '.yaml': ['yaml', 'config', 'devops', 'kubernetes'],
    '.yml': ['yaml', 'config', 'devops', 'kubernetes'],
    '.toml': ['toml', 'config', 'rust'],
    '.ini': ['config'],
    '.xml': ['xml', 'data', 'java'],
    '.csv': ['csv', 'data-science', 'data'],
    '.sql': ['sql', 'database', 'data'],

    # Docs & Markup
    '.md': ['markdown', 'documentation', 'writing', 'notes'],
    '.rst': ['documentation', 'python'],
    '.txt': ['text', 'notes'],
    '.html': ['html', 'web', 'frontend'],
    '.css': ['css', 'frontend', 'web'],
    '.scss': ['sass', 'css', 'frontend'],

    # Infrastructure
    '.tf': ['terraform', 'iac', 'devops', 'infrastructure'],
    '.hcl': ['terraform', 'iac', 'devops'],
    '.dockerfile': ['docker', 'container', 'devops'],
    'Dockerfile': ['docker', 'container', 'devops'],
    '.jenkinsfile': ['jenkins', 'ci-cd', 'devops'],

    # ML & Data
    '.ipynb': ['jupyter', 'notebook', 'data-science', 'ml'],
    '.parquet': ['data-science', 'big-data'],
    '.pkl': ['python', 'ml', 'pickle'],
    '.pt': ['pytorch', 'ml', 'deep-learning'],
    '.pth': ['pytorch', 'ml'],
    '.h5': ['tensorflow', 'ml', 'keras'],

    # Mobile
    '.plist': ['apple', 'ios', 'macos'],
    '.apk': ['android'],
    '.ipa': ['ios', 'apple'],
}


QUERY_SYNONYMS = {
    # Lightweight Chinese aliases for common task wording. The index itself
    # remains user-owned data; these just expand query tokens before scoring.
    '调试': ['debugging', 'troubleshooting', 'bug', 'bugs', 'systematic'],
    '回测': ['backtest', 'backtesting', 'testing', 'trading', 'market-data'],
    'a股': ['stock', 'stocks', 'trading', 'market-data'],
    '股票': ['stock', 'stocks', 'trading', 'market-data'],
    '框架': ['framework', 'systematic', 'development'],
}


def _default_keywords_path() -> Path:
    """Path to the packaged keyword index shipped next to this module."""
    return Path(__file__).resolve().with_name('skills_keywords.json')


def _default_skills_dir() -> Path:
    """Default user skills directory, honoring Hermes profiles."""
    return get_hermes_home() / 'skills'


class SkillMatcher:
    """Fast skill matcher using pre-extracted keywords and file extensions."""

    def __init__(self, keywords_path: Optional[str] = None):
        """
        Initialize the skill matcher.

        Args:
            keywords_path: Path to skills_keywords.json. If None, looks in standard locations.
        """
        self.skills_data: Dict[str, Dict] = {}
        self._load_keywords(keywords_path)

    def _load_keywords(self, keywords_path: Optional[str] = None):
        """Load the pre-extracted skills keywords JSON."""
        module_dir = Path(__file__).resolve().parent
        possible_paths = [
            keywords_path,
            module_dir / 'skills_keywords.json',
            module_dir.parent / 'skills_keywords.json',
            Path.cwd() / 'skills_keywords.json',
            get_hermes_home() / 'skills_keywords.json',
        ]

        for path in possible_paths:
            if not path:
                continue
            candidate = Path(path).expanduser()
            if candidate.exists():
                with candidate.open('r', encoding='utf-8') as f:
                    self.skills_data = json.load(f)
                return

        # If no file found, initialize empty (caller can rebuild)
        self.skills_data = {}

    def is_loaded(self) -> bool:
        """Check if skills data is loaded."""
        return len(self.skills_data) > 0

    def rebuild_index(self, skills_dir: str) -> int:
        """
        Rebuild the keywords index from SKILL.md files.

        Args:
            skills_dir: Path to the skills directory containing SKILL.md files.

        Returns:
            Number of skills indexed.
        """
        from pathlib import Path

        skills_path = Path(skills_dir)
        self.skills_data = {}

        for skill_md in skills_path.rglob("SKILL.md"):
            try:
                with open(skill_md, encoding='utf-8') as f:
                    content = f.read()

                # Extract frontmatter
                frontmatter_match = re.search(r'^---\n(.*?)\n---', content, re.DOTALL)
                if not frontmatter_match:
                    continue

                frontmatter = frontmatter_match.group(1)

                # Extract name
                name_match = re.search(r'^name:\s*(.+)$', frontmatter, re.MULTILINE)
                if not name_match:
                    continue
                skill_name = name_match.group(1).strip()

                # Extract description
                desc_match = re.search(r'^description:\s*(.+?)(?=\n\w+:|\Z)', frontmatter, re.DOTALL | re.MULTILINE)
                description = desc_match.group(1).strip() if desc_match else ""
                description = description.replace('>\n', '').replace('\n', ' ')

                # Extract tags
                tags_match = re.search(r'tags:\s*\[([^\]]+)\]', frontmatter)
                tags = []
                if tags_match:
                    tags = [t.strip().strip('"').strip("'") for t in tags_match.group(1).split(',')]

                # Extract body keywords from "When to Use" or trigger phrases
                body = content[frontmatter_match.end():]
                when_to_use = ""
                when_match = re.search(r'## When to Use\s*\n(.*?)(?=\n## |\Z)', body, re.DOTALL | re.IGNORECASE)
                if when_match:
                    when_to_use = when_match.group(1).strip()

                # Combine all text for keyword extraction
                all_text = f"{skill_name} {description} {' '.join(tags)} {when_to_use}"

                # Extract keywords
                keywords = set()

                # Add tags directly
                keywords.update(tags)

                # Add skill name parts
                keywords.update(skill_name.replace('-', ' ').split())

                # Extract capitalized phrases and technical terms
                for phrase in re.findall(r'\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+)*\b', all_text):
                    if len(phrase) > 3:
                        keywords.add(phrase.lower())

                # Extract quoted phrases from "When to Use" section
                for p in re.findall(r'"([^"]+)"', when_to_use):
                    keywords.add(p.lower())

                # Extract bullet points from "When to Use"
                for bullet in re.findall(r'-\s*(.+?)(?=\n-|\Z)', when_to_use, re.DOTALL):
                    bullet = bullet.strip()
                    if bullet and len(bullet) < 50:
                        keywords.add(bullet.lower())

                # Clean up keywords
                keywords = [k for k in keywords if len(k) > 2 and not k.isspace()]

                self.skills_data[skill_name] = {
                    'description': description,
                    'tags': tags,
                    'keywords': list(set(keywords)),
                    'path': str(skill_md.relative_to(skills_path))
                }

            except Exception as e:
                logger.debug("Error processing %s: %s", skill_md, e)

        return len(self.skills_data)

    def save_index(self, output_path: str):
        """Save the current keywords index to a JSON file."""
        output = Path(output_path).expanduser()
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open('w', encoding='utf-8') as f:
            json.dump(self.skills_data, f, ensure_ascii=False, indent=2)

    def _tokenize(self, text: str) -> List[str]:
        """Tokenize text into words and phrases for matching."""
        # Lowercase and extract words
        text = text.lower()

        # Extract all words
        words = re.findall(r'\b\w+\b', text)
        synonyms = []
        for trigger, aliases in QUERY_SYNONYMS.items():
            if trigger in text:
                synonyms.extend(aliases)
                for alias in aliases:
                    words.extend(re.findall(r'\b\w+\b', alias.lower()))

        # Extract 2-3 word phrases
        phrases = []
        for i in range(len(words) - 1):
            phrases.append(f"{words[i]} {words[i+1]}")
        for i in range(len(words) - 2):
            phrases.append(f"{words[i]} {words[i+1]} {words[i+2]}")

        return words + phrases + synonyms

    def _score_skill(self, skill_name: str, skill_data: Dict, task_tokens: List[str],
                    file_ext: str = "") -> Tuple[int, List[str]]:
        """
        Calculate match score for a single skill.

        Returns:
            (score, matched_keywords) tuple
        """
        score = 0
        matched = []

        keywords = {k.lower() for k in skill_data.get('keywords', [])}
        tags = {t.lower() for t in skill_data.get('tags', [])}

        # Match tokens against keywords and tags
        for token in task_tokens:
            token_lower = token.lower()
            if token_lower in keywords or token_lower in tags:
                score += 2
                matched.append(token)
            elif any(token_lower in kw for kw in keywords):
                # Partial match (token is substring of keyword)
                score += 1
                matched.append(token)

        # Exact skill name match gets big boost
        if skill_name.lower() in ' '.join(task_tokens):
            score += 10

        # File extension matching
        if file_ext:
            ext_key = file_ext.lower()
            if not ext_key.startswith('.'):
                ext_key = f'.{ext_key}'

            # Get domain keywords from extension
            domain_keywords = EXTENSION_DOMAINS.get(ext_key, [])

            # Match domain keywords against skill tags
            for domain in domain_keywords:
                if domain.lower() in tags or domain.lower() in keywords:
                    score += 5
                    matched.append(f"ext:{file_ext}")

        return score, matched

    def match_skills(self, task_prompt: str, file_ext: str = "", top_n: int = 5) -> List[str]:
        """
        Match task prompt against skills and return top N matching skill names.

        Args:
            task_prompt: The user's task description
            file_ext: Optional file extension (e.g., '.py', 'md', 'Dockerfile')
            top_n: Number of top matches to return

        Returns:
            List of skill names, sorted by match score (descending)
        """
        if not self.skills_data:
            return []

        task_tokens = self._tokenize(task_prompt)

        # Score all skills
        scores = []
        for skill_name, skill_data in self.skills_data.items():
            score, _ = self._score_skill(skill_name, skill_data, task_tokens, file_ext)
            if score > 0:
                scores.append((-score, skill_name))  # Negative for ascending sort

        # Sort by score (ascending since we stored negative) and return top N
        scores.sort()
        return [name for (_, name) in scores[:top_n]]

    def match_skills_with_scores(self, task_prompt: str, file_ext: str = "",
                                  top_n: int = 5) -> List[Tuple[str, int, List[str]]]:
        """
        Match skills and return detailed info: (skill_name, score, matched_keywords).

        Returns:
            List of tuples (skill_name, score, matched_keywords)
        """
        if not self.skills_data:
            return []

        task_tokens = self._tokenize(task_prompt)

        results = []
        for skill_name, skill_data in self.skills_data.items():
            score, matched = self._score_skill(skill_name, skill_data, task_tokens, file_ext)
            if score > 0:
                results.append((skill_name, score, matched))

        # Sort by score descending
        results.sort(key=lambda x: -x[1])
        return results[:top_n]


# Global singleton instance for easy use
_matcher: Optional[SkillMatcher] = None


def get_matcher(keywords_path: Optional[str] = None) -> SkillMatcher:
    """Get or create the global SkillMatcher instance."""
    global _matcher
    if _matcher is None:
        _matcher = SkillMatcher(keywords_path)
    return _matcher


def match_skills(task_prompt: str, file_ext: str = "", top_n: int = 5) -> List[str]:
    """
    Convenience function to match skills using the global matcher.

    This is the main API for Hermes to use.

    Args:
        task_prompt: The user's task description
        file_ext: Optional file extension (e.g., '.py', 'md')
        top_n: Number of top matches to return (default: 5)

    Returns:
        List of top N skill names, sorted by match score (descending)
    """
    matcher = get_matcher()
    return matcher.match_skills(task_prompt, file_ext, top_n)


def ensure_index_built(
    skills_dir: Optional[str] = None,
    output_path: Optional[str] = None,
    force: bool = False,
) -> bool:
    """
    Ensure the skills index exists, building it if necessary.

    Args:
        skills_dir: Path to skills directory
        output_path: Where to save the index
        force: If True, always rebuild even if index exists

    Returns:
        True if index was (re)built, False if it already existed.
    """
    global _matcher

    skills_path = Path(skills_dir).expanduser() if skills_dir else _default_skills_dir()
    index_path = Path(output_path).expanduser() if output_path else _default_keywords_path()

    if force or not index_path.exists():
        matcher = SkillMatcher()
        count = matcher.rebuild_index(str(skills_path))
        matcher.save_index(str(index_path))
        _matcher = matcher  # Update global instance
        return True

    # Load existing if not already loaded
    if _matcher is None or not _matcher.is_loaded():
        _matcher = SkillMatcher(str(index_path))
    return False
