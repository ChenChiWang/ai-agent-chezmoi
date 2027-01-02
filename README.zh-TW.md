[English](./README.md) | **繁體中文**

# Claude Code + Codex + Antigravity CLI 設定同步（chezmoi）

把 Claude Code、Codex 與 Antigravity CLI（`agy`）的**可攜設定**（全域指示、skills、settings）
放進一份 chezmoi source，同步到你的每一台機器，並讓 agent 自己在**開工與收工時安全地同步**：
開工先拉最新、收工經你核准後才發布。macOS、Linux、透過 WSL 的 Windows，以及經 Git Bash 的原生 Windows
都可以完整同步；原生 Windows 也可以只跟隨共用規則。見[平台](#平台)。
Antigravity CLI（`agy`）支援為新增功能，只在一台原生 Windows 機器上執行過：當時它收到了指示與 skills，但無法執行同步檢查；不支援 Gemini CLI。

## 讓 agent 幫你上線（推薦）

不管是第一台機器還是新加入的機器，開 Claude Code 或 Codex，只要說一句：

> Clone `https://github.com/ChenChiWang/ai-agent-chezmoi`，然後照 `setup/AGENT-SETUP.md` 把這台機器上線。

**agent 會自己做**：先問你是接入既有私有 repo 還是第一次建立，然後唯讀自檢（`setup/preflight.sh`）、
提出缺少工具的安裝命令並在你確認後執行、釘版本安裝 Gitleaks 並核對官方 SHA-256、核對 GitHub 主機指紋、
建立或接入 chezmoi source 並摘要 diff、推導參數檔內容、部署後自檢（`doctor`）、第一次 `status` 與 `check`。

**只有這幾件事需要你**：把 SSH 公鑰貼到 GitHub、第一次建立時提供一個空的私有 repo、執行需要 sudo
的步驟（例如在 Ubuntu 24.04 升級 Git、在 WSL 建立一般使用者）、決定既有設定是否覆寫或怎麼併入、決定
`writer` 與 `auto_in`（見下方參數檔）、核准每一次 push（含第一次）。agent 不會用 sudo、不會放寬
sandbox、不會替你核准。

第一次建立時會多做的事見[第一台機器](#第一台機器還沒有私有-repo)。人工流程與結果對照表見
[`docs/new-machine.md`](./docs/new-machine.md)。

## 它做什麼

一份 source 依 `profile` 產生各已啟用 agent 的設定：

| source（`.chezmoitemplates/ai/`） | 產生到 |
|---|---|
| `shared/instructions.md` + `adapters/claude.md` | `~/.claude/CLAUDE.md` |
| `shared/instructions.md` + `adapters/codex.md` | `~/.codex/AGENTS.md` |
| `shared/instructions.md` + `adapters/agy.md`（透過 [`examples/agy/`](./examples/agy/) 啟用） | `~/.gemini/GEMINI.md` |
| `shared/skills/<name>/SKILL.md` | `~/.claude/skills/<name>/`、`~/.agents/skills/<name>/` 與 `~/.gemini/skills/<name>/` |
| `shared/scripts/`（同步引擎、secret scanner） | `~/.config/ai-agent/bin/` |
| `dot_claude/settings.json` | `~/.claude/settings.json` |

**不同步**：`~/.claude.json`、`.credentials.json`、`settings.local.json`、`~/.codex/auth.json`、
`~/.gemini/antigravity-cli/`、`~/.gemini/config/`、`~/.gemini/settings.json`、`~/.gemini/oauth_creds.json`、
sessions／history／cache／plugins，以及任何 `*.key`、`*.pem`、`*.token`。完整清單見
[`examples/chezmoi/.chezmoiignore`](./examples/chezmoi/.chezmoiignore) 與
[`examples/agy/.chezmoiignore`](./examples/agy/.chezmoiignore)。憑證與 MCP token 每台機器各自設定。

**MCP server 也不同步。**可攜的只有 server 的定義：執行檔、token 與 OAuth 狀態本來就必須存在於每台機器上，
而且各產品都把使用者層級的定義放在自己會持續改寫的檔案裡（`~/.claude.json`、`~/.codex/config.toml`、
`~/.gemini/antigravity-cli/`、`~/.gemini/config/`），由 source 產生的檔案無法接管。建議改在私有的 `shared/instructions.md` 放一份簡短的清單：預期要有哪些
server、各自怎麼安裝、需要哪些環境變數的名稱（不寫值），agent 就能在需要的機器或專案上新增。這是 agent
遵守的指示，不是引擎強制執行的檢查。claude.ai 帳號上設定的 connector 與專案自己的 `.mcp.json` 不屬於
本機的使用者設定，這裡沒有需要同步的東西。

**agent 的三個 checkpoint**（寫在共用指示裡，每個已啟用的 agent 都遵守）：

1. **開工**：每個 session 第一回合先跑 `status` 與 `check`，落後就建 plan 套用（每天只真的探測遠端一次）。
2. **記錄**：確認為長期有效的偏好或規則，寫進 source，回報「本機已記錄」。
3. **收工**：source 有修改時建 push plan，**你核准後**才 commit 與 push。

**安全機制**：每次寫入前用 Gitleaks 掃描；`in`／`push` 都經過可審閱的 plan；`writer` 決定哪個 agent
可以發布；plan 綁定 source 狀態，狀態變了就作廢重建；引擎不碰 stash、reset、rebase 或 force push。
部署檔一律是 `644`／`755` 或更嚴格：group 或其他人可寫入的檔案會列在 plan 裡並收回。只預先允許唯讀的
同步指令，所以 `in` 與 `push` 一定會經過 Claude Code 的權限確認。

## 平台

| 平台 | 能做什麼 | 依據 |
|---|---|---|
| macOS | 完整同步：上線、checkpoint、記錄與發布 | 實機；CI `macos-15` |
| Linux | 完整同步 | CI `ubuntu-24.04` 執行全部測試；目前唯一的實機上線是在 WSL 內 |
| Windows（透過 WSL2） | 完整同步，Claude Code 在 WSL 內執行（CLI，或以 WSL 模式開啟的 VS Code 擴充） | WSL2 Ubuntu 24.04 以 `claude` profile 實機上線一次；VS Code WSL 模式已驗證；CI `windows-2025 (WSL2 Ubuntu 24.04)`，umask `002`；Codex 尚未驗證 |
| 原生 Windows | 完整同步：經 Git Bash（Windows 版 Claude Code 的 Bash 工具）上線、checkpoint、記錄與發布，指令完全相同。只想接收規則的機器仍可用跟隨模式 `setup/windows-follow.ps1`（預覽、Gitleaks 掃描，再只套用你看過的版本） | 一台實機 Windows 11，writer 為 Claude Code：對私有 source 上線、接收一次引擎更新、發布一次修改，macOS 與 WSL 收到的內容與執行位元都正確；Codex 與 `agy` 尚未以 writer 身分驗證；CI `windows-2025 (native engine)` 與 `windows-2025 (native follower)` |

原生 Windows 自 2026-10-09 起經 Git Bash 執行引擎：擁有者與權限用 ACL 判定、重導向涵蓋 junction、沒有
mode bits（見 [`docs/sync-v2.md`](./docs/sync-v2.md) 的平台層）。原生引擎的 CI job 自 2027-01-02 起必須通過，
它執行引擎端對端、`test-scanner.py` 與 `test-write.py`；`test-layout.py`、`test-migration.py`、
`test-offline-status.py` 與 shell 測試只在 POSIX 執行。Windows 的說明見
[`docs/wsl.md`](./docs/wsl.md)：WSL 上線、VS Code、第 7 節的跟隨模式與第 8 節的原生完整同步。

## 需求

| 項目 | 要求 |
|---|---|
| 作業系統 | 完整同步：macOS、Linux、透過 WSL2 的 Windows，或經 Git Bash 的原生 Windows；原生 Windows 也可以只跟隨（見[平台](#平台)） |
| Git | 2.45 以上（需支援 `--no-lazy-fetch`） |
| chezmoi | 2.71 系列已測；本機的 `~/.config/chezmoi/chezmoi.toml` 要設定 `umask = 0o022`（上線流程會處理），部署權限才不會跟著 shell 的 umask |
| Python | 3.9 以上，只用標準函式庫 |
| Gitleaks | **必須是 8.30.1**（`setup/install-gitleaks.sh`，原生 Windows 用 `setup/install-gitleaks.ps1`，會釘版本安裝到 `~/.local/bin` 並核對官方 SHA-256） |
| SSH | 金鑰能存取私有 repo，主機已在 `known_hosts`；不支援帶憑證的 HTTPS |

## 參數檔 `~/.config/ai-agent/sync.local.json`

每台機器一份，不同步，權限 600。平常 agent 不會替你建立；只有在上線流程中、值經你確認後才會寫。

```json
{
  "source": "/Users/you/.local/share/chezmoi",
  "destination": "/Users/you",
  "profile": "claude-codex",
  "remote": "ssh://git@github.com/OWNER/dotfiles.git",
  "branch": "main",
  "plan_dir": "/Users/you/.local/state/ai-agent/plans",
  "author_name": "you",
  "author_email": "you@example.com",
  "writer": "claude",
  "auto_in": false
}
```

**`writer`：哪個 agent 可以套用與發布**

| 值 | 意義 | 適合 |
|---|---|---|
| `"claude"`、`"codex"` 或 `"agy"` | 只有它可以 `in`／`push`，其他只記錄並回報待發布 | 一主一輔（建議起點） |
| `["claude", "codex"]`（或 `claude`、`codex`、`agy` 任一子集） | 清單內的都可以；一邊剛推完，另一邊的 plan 會過期重建 | 多個 agent 平等使用 |
| `"any"` 或省略 | 不檢查角色 | 只用一個 agent 的機器 |
| `"none"` | agent 一律不發布，由你不帶 `--agent` 自己跑 `push` | 發布永遠由人做 |

**`auto_in`：不經詢問套用 incoming 的共用文字**（只限 instructions、skills、adapters；腳本、settings、
metadata 仍要人工核准）。只有你是私有 repo 唯一推送者時才開：能推到那個 repo 的人，就能改所有機器上
agent 的指令。

其他欄位：`profile` 填 `claude`、`codex`、`claude-codex`、`agy`、`claude-agy`、`codex-agy` 或
`claude-codex-agy`（若 repo 包含比本機部署更多的產品，可用 `repository_profile` 指定超集）；`plan_dir`
必須在 source 之外，也不能在 `.claude`、`.codex`、`.agents`、`.gemini`、`.config/ai-agent` 之下；
`remote` 用 `ssh://` 或 `git@host:path`。Codex 預設 sandbox 沒有網路也不能寫 HOME，所以 `check` 會回
`CHECK_SKIPPED`，讓 Claude 當 writer 即可，不要為了同步放寬 sandbox。在唯一測試過的原生 Windows 11
機器上，Antigravity CLI（`agy`）1.6.7 的 sandbox 阻止引擎啟動，agent 回報檢查無法執行；已驗證的範圍與既有 source 的啟用步驟見
[Enabling agy](./docs/sync-v2.md#enabling-agy)。

## 日常使用

正常情況下你不必打命令，agent 會在開工與收工時自己跑。需要手動時：

```sh
# 離線：source 與 HOME 有沒有變更或 drift
sh ~/.config/ai-agent/bin/sync.sh status --config ~/.config/ai-agent/sync.local.json
# 遠端是否有新 commit（每天快取一次，--force 重探）
sh ~/.config/ai-agent/bin/sync.sh check  --config ~/.config/ai-agent/sync.local.json --agent claude
# 部署後唯讀自檢，逐項 OK/WARN/FAIL
sh ~/.config/ai-agent/bin/sync.sh doctor --config ~/.config/ai-agent/sync.local.json
# 拉最新：建 incoming plan（印出 PLAN_ID），審閱後套用
sh ~/.config/ai-agent/bin/sync.sh plan --operation in --config ~/.config/ai-agent/sync.local.json --agent claude
sh ~/.config/ai-agent/bin/sync.sh in --config ~/.config/ai-agent/sync.local.json --agent claude --approve PLAN_ID
# 發布：建 push plan，審閱後推送
sh ~/.config/ai-agent/bin/sync.sh plan --operation push --config ~/.config/ai-agent/sync.local.json --agent claude --message "docs: ..."
sh ~/.config/ai-agent/bin/sync.sh push --config ~/.config/ai-agent/sync.local.json --agent claude --approve PLAN_ID
```

注意：`plan` 與 `in`／`push` 之間不要對 source 跑 `git status`，否則 plan 會 `BLOCKED_STALE_PLAN`
要重建。每個結果碼的意思與處理見 [`docs/new-machine.md` 第 7 節](./docs/new-machine.md)。

互動模式的 Claude Code 每次執行 `sync.sh` 都會先問，除非 `settings.json` 的 `permissions.allow` 預先允許。
[範例 settings](./examples/chezmoi/dot_claude/settings.json) 只預先允許唯讀的子指令（`Bash(sh ~/.config/ai-agent/bin/sync.sh status:*)`、
`check:*`、`doctor:*`、`plan:*`），所以開工檢查不會打擾你，`in` 與 `push` 則一定會先問。不要用涵蓋全部的
`sync.sh:*`：它會讓寫入與發布不經詢問就執行，`doctor` 也會對它回報 WARN。

**原生 Windows** 說同一句話就能經 Git Bash 上線（細節見 [`docs/wsl.md`](./docs/wsl.md)
第 8 節）。只想接收共用規則的機器改用跟隨模式，分兩步套用到 `~/.claude`（第 7 節）：

```powershell
powershell -ExecutionPolicy Bypass -File setup\windows-follow.ps1                 # 預覽：不改任何東西
powershell -ExecutionPolicy Bypass -File setup\windows-follow.ps1 -Apply -Expect <REMOTE_HEAD>
```

在那裡不要執行不帶路徑的 `chezmoi apply` 或 `chezmoi update`：它們會部署引擎。

## 第一台機器（還沒有私有 repo）

同一句話也適用：agent 會走 `setup/AGENT-SETUP.md` 的 **4B** 路徑，以
[`examples/chezmoi/`](./examples/chezmoi/) 為範本在 `~/.local/share/chezmoi` 建立你的私有 source，
把既有的 `~/.claude/CLAUDE.md`、`settings.json` 內容併進 source（每一步先給你看、經你確認），
`chezmoi apply` 後掃描、做第一個 commit，並在你核准後推到你提供的**空的私有 repo**。之後每台機器都走一般流程。

skill 集合由 source 自己決定：`shared/skills/` 底下每個含有 `SKILL.md` 的目錄，加上 source 服務的每個 agent 各一個單行包裝檔。
新增或移除 skill 和其他的 source 修改一樣，經過核准的 plan 發布與接收（見
[skill set](./docs/sync-v2.md#skill-set)）。已知限制：一個 skill 只有一個 `SKILL.md`，帶有其他檔案的 skill
維持不納管；既有的 legacy v1 使用者若要保留轉換與
rollback，另見 [migration readiness](./docs/history/migration-readiness.md)。

**不可**對本公開 repo 執行 `chezmoi init --apply`，也不可整包覆蓋現有 agent 設定。

## 文件地圖

| 文件 | 內容 |
|---|---|
| [`AGENTS.md`](./AGENTS.md) | 在這個 repo 工作的規則：什麼屬於這裡、GitHub 流程、測試；`CLAUDE.md` 引用它（英文） |
| [`setup/AGENT-SETUP.md`](./setup/AGENT-SETUP.md) | 給 agent 的上線手冊，每步標明「agent 做」或「問使用者」 |
| [`docs/new-machine.md`](./docs/new-machine.md) | 給人的上線與驗收指南、結果碼對照表、跨機器端到端測試 |
| [`docs/wsl.md`](./docs/wsl.md) | Windows：WSL 上線、WSL 模式的 VS Code、原生跟隨模式、已知限制、驗證紀錄 |
| [`docs/sync-v2.md`](./docs/sync-v2.md) | 引擎契約：profile、參數檔、角色、plan、lock、復原、啟用 `agy` |
| [`examples/agy/`](./examples/agy/README.md) | Antigravity CLI（`agy`）參考覆蓋層，透過 `migration --mode enable-agy` 套用（非獨立 source） |
| [`docs/secret-scanner.md`](./docs/secret-scanner.md) | scanner 契約與測試 |
| [`docs/production-layout.md`](./docs/production-layout.md) | source 位於 HOME 之下時的安全邊界 |
| [`docs/architecture-adjustment-plan.md`](./docs/architecture-adjustment-plan.md) | 2026-09-26 架構調整計畫與執行紀錄 |
| [`docs/implementation-status.md`](./docs/implementation-status.md) | 目前狀態與未完成項目 |
| [`docs/history/`](./docs/history/) | 已完成的遷移程序與 phase 紀錄 |
| [`archive/`](./archive/README.md) | 已停止維護的 bootstrap／launcher／guardian，**不得安裝** |

## 測試

```sh
sh tests/test-render.sh && sh tests/test-status.sh && sh tests/test-status-golden.sh && sh tests/test-preflight.sh
python3 tests/test-write.py && python3 tests/test-layout.py
python3 tests/test-migration.py && python3 tests/test-offline-status.py
python3 tests/test-scanner.py                    # 需要真實 Gitleaks 8.30.1
sh tests/session-acceptance.sh claude|codex      # 呼叫真實模型驗收開工檢查，有費用，手動執行
```

Commit／push 只在臨時本機 fixture 執行，測試不會碰你的私有 repo。CI（[`.github/workflows/tests.yml`](./.github/workflows/tests.yml)）
在 Ubuntu 24.04、macOS 15 與 WSL2 Ubuntu 24.04 上執行 `session-acceptance.sh` 以外的全部測試，
並在原生 Windows 執行跟隨模式的端對端測試（`.github/ci/test-windows-follow.ps1`），以及
原生引擎端對端測試（`.github/ci/test-windows-engine.py`：對 fixture 跑完整的 `plan`／`push`／`in` 迴圈），
同一個 job 也原生執行 `tests/test-scanner.py` 與 `tests/test-write.py`。

## Legacy v1

[`chezmoi-claude-setup.md`](./chezmoi-claude-setup.md) 與 [`examples/dotfiles-sync/`](./examples/dotfiles-sync/)
是只同步 `~/.claude` 的第一版：`in`／`status`／`push` 直接包 `chezmoi update`、`re-add` 與 git push，
當初以 Windows Git Bash 為前提設計。保留給既有使用者，但它的 `status` 會改 source 與 index、先輸出 diff 才掃描、`push` 不強制掃描。
新使用者請直接用 v2。

## 安全提醒

- 任何 token、API key、credentials 都不得進 repo；v2 每次寫入前都會掃描，但 ignore 與掃描是多層防護，不是保證。
- 你自己的同步 repo 請開 **private**。本專案是公開的範本與引擎，不含任何個人機密。

## License

[MIT](./LICENSE)
