# Code signing policy

## Scope

This policy applies to official Windows releases of **PT2VHF Mesh Analyzer** built from:

https://github.com/alexpmr/PT2VHF-Mesh-Analyzer

The project source code is licensed under the GNU General Public License v3.0; see [LICENSE](LICENSE). Third-party components keep their own licenses.

## Current signing status

Official Windows releases are **not signed yet**. The project is applying for the SignPath Foundation Open Source Code Signing program.

Once signing is active, the repository, the download page (https://www.pt2vhf.com/mesh) and this policy will state:

> Free code signing provided by SignPath.io, certificate by SignPath Foundation

Until then, Windows reports the publisher as unknown.

## Signed artifacts

Only these Windows files, produced from this repository's source, may be signed:

- `PT2VHF-Mesh-Analyzer.exe`: the application, also published as the portable EXE and inside the portable ZIP.
- `PT2VHF-Mesh-Analyzer-Setup-Win10-Win11-x64.exe`: the Inno Setup installer, published under its versioned and legacy names.

The project signing identity is never used for third-party or upstream binaries that are not built by this project's workflow.

## Build provenance

Signed binaries must:

1. Be built from this repository.
2. Be built by the GitHub Actions workflow `.github/workflows/windows.yml` on GitHub-hosted Windows runners.
3. Pass the automated test suite before packaging.
4. Carry the version recorded in `VERSION`.
5. Be uploaded as GitHub Actions artifacts and submitted to SignPath from that same workflow run.
6. Be published only from the release job of that workflow, after the signature is verified as `Valid`.

Pull requests never request a signature. No developer workstation may produce a signed official release.

## Team roles

This is a single-maintainer project.

- **Committer and reviewer:** Alex Rodrigues, GitHub [alexpmr](https://github.com/alexpmr)
- **Signing approver:** Alex Rodrigues, GitHub [alexpmr](https://github.com/alexpmr)

This section must be updated before anyone else takes part in committing, reviewing or approving signatures.

## Release approval

Every signing request matches a reviewed commit on `main` (or a `v*` tag) and needs manual approval in SignPath, as the release signing policy requires.

Signing is never used for:

- locally modified binaries;
- artifacts built outside the GitHub Actions workflow;
- third-party executables that are not built from this project's source;
- test builds presented as releases.

## Credential handling

- Code signing private keys are held by SignPath. They are never stored in this repository, in releases, in workflow logs or on the project website.
- The SignPath API token and organization ID are stored only as GitHub Actions secrets.
- Maintainers use multi-factor authentication on GitHub and on SignPath.

## Privacy

See [PRIVACY.md](PRIVACY.md). The application has no advertising, analytics or hidden telemetry.

## Security

See [SECURITY.md](SECURITY.md) to report a vulnerability.
