---
description: Commit and push all project changes to private GitHub repository
---

# Git Commit Workflow

**Rule**: After making any project changes, always commit and push to the private GitHub repository.

## Steps

1. Check current git status to see all changes:
```bash
git status
```

2. Stage all changes:
```bash
git add .
```

3. Commit with a descriptive message:
```bash
git commit -m "Description of changes made"
```

4. Push to the private repository:
```bash
git push origin main
```

## Notes
- Always use meaningful commit messages that describe what was changed
- Ensure the repository is private (check in GitHub settings if unsure)
- If this is the first push, you may need to set the upstream:
  ```bash
  git push -u origin main
  ```
