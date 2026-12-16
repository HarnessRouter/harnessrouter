# What a Task's Sandbox Includes

The Community Edition task sandbox provides a standardized isolated environment for agent execution. The resource allocations, pre-installed tools, and runtime constraints are defined as follows:

- **Languages & Runtimes:** Python 3.11+, Node.js 20+, and Bun.
- **System Tools:** `git`, `ffmpeg`, curl, wget, and a headless Chromium browser instance.
- **Default Resources:**
  - **CPU:** Default limit of 2 vCPUs (adjustable via `HARNESS_SANDBOX_CPU`).
  - **Memory:** Default limit of 4GB RAM (adjustable via `HARNESS_SANDBOX_MEMORY`).
  - **Disk:** Default 20GB ephemeral storage (adjustable via `HARNESS_SANDBOX_DISK_GB`).
  - **Run Time:** Maximum execution timeout defaults to 30 minutes per task (adjustable via `HARNESS_TASK_TIMEOUT_SECONDS`).
- **Network Access:** Sandboxed tasks have restricted outbound internet access by default, with whitelist support configurable via network security policies.
