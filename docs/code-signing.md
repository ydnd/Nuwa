# Code signing policy

**Nuwa (女娲) · Windows x64 · 2026-12-26**

**Current status.** The Windows installer for `v1.0.1-beta` is unsigned. Nuwa is preparing an application for free signing through SignPath Foundation. No Foundation approval, certificate or signed release is claimed. GitHub’s Verified badge authenticates the source commit. It does not authenticate the installer.

[Privacy policy](privacy.md) · [Release information](release.md) · [Third-party components](../THIRD_PARTY.md)

## Verify a download

Download `Nuwa-Setup-x64.exe` from the Releases section of this repository. Check the version and SHA-256 published **for that release**. To inspect a file before running it, use its Windows Properties dialog or these read-only PowerShell commands from the download folder.

```powershell
Get-FileHash -Algorithm SHA256 -LiteralPath .\Nuwa-Setup-x64.exe
Get-AuthenticodeSignature -LiteralPath .\Nuwa-Setup-x64.exe |
    Format-List Status,SignerCertificate,TimeStamperCertificate
```

Both the original beta and this update lack Authenticode signatures. A checksum detects a mismatch with the published file but gives no independent publisher guarantee. For a future release marked signed, expect a valid signature, the publisher named in its release notes and a trusted timestamp. Stop if the publisher or checksum differs, the signature is invalid, or a promised signature is missing. Do not disable Windows protection.

## Who can authorize signing

The following roles apply to future signed builds. The repository owner is the public account shown immediately before the repository name on this project's GitHub home page. “Nuwa Maintainers” is a commit display name. It does not identify a separate signing account.

| Role | Member and responsibility |
| --- | --- |
| Committer | The repository owner accepts changes into the release branch. |
| Reviewer | The repository owner reviews every external contribution, including workflows, build scripts and model sources, before merging it. |
| Signing approver | Only the repository owner may manually approve a signing request after checking its source and build evidence. |

The roles currently designate the same account. The project makes no claim of independent two-person review. All participants must use multi-factor authentication for source hosting and SignPath before taking part in signing. Additional members must be listed here before they can sign or approve releases.

## Requirements for a signed release

1. **Check provenance.** Identify the reviewed commit, source tree, build run and artifact hashes. Build from that revision on a clean hosted Windows runner. Reject local uploads, unreviewed workflow changes and artifacts from pull requests. Preserve the dependency inventory and license evidence.
2. **Limit the scope.** Only project-built files may receive the project signature. Proposed targets are `女娲.exe`, `PaperWordUI.dll`, `PaperWordEngine.exe` and the final `Nuwa-Setup-x64.exe`. Third-party libraries and model weights must retain their upstream identities. Resolve license eligibility, bundled bootloader treatment and any uninstaller requirements with the signing provider first.
3. **Check the request.** Require verified build origin, an explicit file list, matching product and release version metadata and a manual decision for every signing request. Do not submit user documents, local review data or private credentials.
4. **Verify the result.** Check the approved signatures and timestamps on inner binaries before packaging. Verify the final signed installer, install and test it on a clean system, and compute the download checksum from the final bytes. Publish only after verification. Record the signing service, publisher, build and checksum on the download page. Do not silently replace old downloads.
5. **Respond to problems.** If an artifact appears altered or a signing identity is at risk, suspend signing and distribution of the affected file, preserve the build evidence, investigate with the provider, request revocation where appropriate, and publish a notice with the affected version and digest. For public reports, provide only a version, digest and redacted description through Issues.

These are release requirements for future signed builds. The beta workflow tests and publishes an unsigned CPU installer. It does not submit signing requests.

## 中文说明

女娲 `v1.0.1-beta` 安装程序尚未进行 Windows 代码签名，项目正在准备 SignPath Foundation 申请。GitHub 提交签名、下载文件的 SHA-256 和 Windows 发布者签名各自核验不同的内容。

目前由 GitHub 仓库所有者负责合入代码、审核外部贡献和人工审批签名申请。启用签名前，所有参与者须在代码托管平台和签名平台启用多因素认证。每次申请都要核对来源、文件清单、产品名和版本，第三方组件不使用项目证书代签。

请从本仓库的 Releases 下载。对已声明签名的版本，核对签名状态、发布者、时间戳和最终文件摘要。发现异常时停止安装，不要关闭系统防护。请勿在公开反馈中附上真实文件、个人资料、证书或完整日志。

[SignPath Foundation requirements](https://signpath.org/terms) · [SignPath GitHub integration](https://docs.signpath.io/trusted-build-systems/github)
