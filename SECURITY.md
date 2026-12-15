# Security policy

## Reporting a vulnerability

**Do not report security problems in public issues, discussions or pull requests.** That includes a playbook command that downloads from a compromised or look-alike source, a leaked credential, or a weakness in this repository's CI or automation.

Report it privately instead:

- **Email:** [psirt@amd.com](mailto:psirt@amd.com), the AMD Product Security team. For the AMD disclosure process, see [AMD Product Security](https://www.amd.com/en/resources/product-security.html).
- **GitHub:** when private vulnerability reporting is enabled for this repository, a **Report a vulnerability** button appears on the [Security tab](https://github.com/amd/playbooks/security). Use it or email, not both.

Please include the playbook or file, the commit or date you saw it, what an attacker could do, and steps to reproduce.

## Automation

This repository runs AI agents that read every issue and pull request (see `.github/agent/README.md`). When a report looks like a security problem, they publish no fix and no analysis of it, not even in workflow artifacts, and that holds even when a maintainer asks for a fix. They reply only with a pointer to this page and flag a maintainer.
