---
alwaysApply: true
---

## Seed File Status

PROJECT_SEED.md was executed on 03-23-2026 13:03. This file should not be referenced or re-run unless the user explicitly requests it. For project context, refer to project_log.md instead.

---

## Project Log Maintenance

When making significant changes to the project, automatically update `project_log.md` following these rules:

### Formatting Rules
1. **Day entries**: Heading 3 (`###`) with format `MM-DD-YYYY`
   - Reverse chronological order (newest at top)
2. **Time entries**: Heading 4 (`####`) with 24-hour format `HH:MM`
   - Chronological order within each day
3. **Human text**: Plain format at top of day/time entries
4. **AI updates**: Bold format, placed under separator:
   ```
   -----
   ##### AI Log Updates
   ```

### When to Update
- New file creation (note purpose, inputs/outputs)
- Dependency additions
- Configuration changes
- Algorithm or approach changes (include reasoning)
- Significant failures or pivots

### Update Process
1. Check for existing day entry (`### MM-DD-YYYY`)
2. If exists, find or create time entry (`#### HH:MM`)
3. Add AI updates under the separator section in bold
4. If no day entry exists, create one at the top of the log

---

## Package Installation

**NEVER install packages globally.** All packages must be installed to a virtual environment.

### Rules
1. **Check for existing venv** — look for these common directories in project root:
   - `venv/`
   - `.venv/`
   - `env/`
   - `.env/`
   - Any directory containing `pyvenv.cfg`

2. **If venv exists**: Activate it before running pip install

3. **If no venv exists**:
   - **Do NOT install globally**
   - Ask the user: "No virtual environment found. Should I create one? (Recommended name: `.venv`)"
   - Only proceed after user confirms
   - Create with: `python -m venv .venv`

4. **Verify activation**: Before running `pip install`, confirm the Python path points to the venv:
   - Run `which python` (Unix) or `where python` (Windows)
   - The path should contain the venv directory name

5. **Never use `sudo pip install`** — this is always wrong

### Alternative Environment Managers
If using conda, poetry, pipenv, or another environment manager, follow that tool's conventions instead of the above rules. The principle remains: never install to the global Python environment.

> **WSL Note:** Virtual environments must reside in the WSL-native filesystem (`/home/...`), not on a Windows-mounted path (`/mnt/c/...`). A venv on `/mnt/c/` will exhibit severe performance degradation and may produce broken symlinks.

---

## Scripts README Maintenance

When adding, modifying, or removing scripts in the `Scripts/` directory, update `Scripts/SCRIPTS_README.md`:

### When to Update
- New script added — add entry with description, usage instructions, inputs/outputs
- Script modified significantly — update its documentation
- Script removed — remove its entry
- Run order changes — update the execution order section

### Required Information per Script
- **Purpose**: What the script does (1-2 sentences)
- **Usage**: How to run it (exact command)
- **Inputs**: What it expects (files, environment variables, arguments)
- **Outputs**: What it produces (files, artifacts, side effects)
- **Dependencies**: Other scripts that must run first

---

## Additional Project-Specific Rules

### WSL Filesystem Rules (if applicable)

- **Project root must be WSL-native** (`/home/...`). Never create or move the project under `/mnt/c/`.
- **Virtual environments must be WSL-native.** Do not create venvs on Windows-mounted paths.
- **Use relative paths in scripts and configs.** Avoid hardcoding absolute paths, especially `/mnt/c/` paths.
- **For data ingestion from Windows**: copy files into the project tree rather than referencing `/mnt/c/` paths in pipeline code.

[Add additional rules specific to this project as needed]
