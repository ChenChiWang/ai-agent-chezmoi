# 在 Windows 上透過 WSL 上線

> 對象：Windows 使用者，以及被指派協助上線的 agent。
> Windows 有三條路：WSL2（第 1～5 節）、原生 Windows 經 Git Bash 的完整同步（第 8 節），
> 以及只接收規則的跟隨模式（第 7 節）。前兩條都是正式支援。Cygwin 不支援。

WSL 內的上線流程跟 Linux 相同（`setup/AGENT-SETUP.md` 的 Step 1～7）。這份文件只記錄 WSL
特有、而且實際上線時會踩到的地方。

## 1. 準備 WSL

**用一般使用者，不要用 root。** 有些 WSL 安裝的預設使用者是 root。請在 WSL 內以 root 身分建立
使用者，並設成預設：

```sh
adduser NAME
usermod -aG sudo NAME
printf '\n[user]\ndefault=NAME\n' >> /etc/wsl.conf
```

然後在 PowerShell 執行 `wsl --terminate <distro>` 重新啟動。這會結束該 distro 內所有正在
執行的程式。

**所有東西都放在 Linux 檔案系統上。** 公開 repo 的 clone、chezmoi source、HOME、參數檔和
plan_dir 都要在 WSL 的 ext4 上（例如 `~/src`、`~/.local/share/chezmoi`），不能放在
`/mnt/c`。`/mnt/c` 是 Windows 磁碟，`chmod 600` 在上面會變成 `777`，參數檔和 plan_dir
的權限要求因此無法成立。

## 2. 工具

| 工具 | WSL 上的做法 |
| --- | --- |
| Git 2.45+ | Ubuntu 24.04 內建 2.43，版本不夠。由使用者用 sudo 加入官方 PPA：`add-apt-repository -y ppa:git-core/ppa && apt update && apt install -y git`。agent 不執行 sudo |
| chezmoi 2.71 | preflight 提示的 `brew install` 不適用。改用官方安裝腳本並指定已測版本，裝到 `~/.local/bin`（會核對官方 SHA-256）：先把 `https://get.chezmoi.io` 下載成檔案，再執行 `sh install.sh -b ~/.local/bin -t v2.71.1` |
| Python 3.9+ | Ubuntu 內建即可 |
| Gitleaks 8.30.1 | `sh setup/install-gitleaks.sh`，與 Linux 相同 |

Ubuntu 的 `~/.profile` 在 `~/.local/bin` 存在時才會把它加進 PATH，而且只有 login shell 會讀
`~/.profile`。所以裝完要開新的終端機；從外部呼叫時要用 `bash -l`。

## 3. Claude Code 與 Codex 要裝在 WSL 內

WSL 預設會把 Windows 的 PATH 附加進來，所以 WSL 內的 `claude` 可能解析到 Windows 版，例如
`/mnt/c/Users/<user>/AppData/Roaming/npm/claude`。Windows 版管理的是 Windows 端的
`~/.claude`，不是 WSL 的 HOME。preflight 在這種情況會回報：

```
WARN claude: Windows binary at /mnt/c/... -> install Claude Code inside WSL (docs/wsl.md)
```

在 WSL 內用官方 native installer 安裝 Claude Code（裝到 `~/.local/bin/claude`，不需要 sudo），
然後確認 WSL 版排在前面：

```sh
which -a claude     # 第一行應為 ~/.local/bin/claude
```

WSL 版要另外登入：在 WSL 終端機執行一次 `claude`。Codex 同理要裝在 WSL 內，但目前尚未在 WSL
上驗證。

### 用 VS Code：不必另外裝 CLI

VS Code 的 Claude Code 擴充在 WSL 模式下會自帶 Linux 版的執行檔
（`~/.vscode-server/extensions/anthropic.claude-code-*/resources/native-binary/claude`），
讀寫的是 WSL 的 `~/.claude`，所以同步的設定與開工檢查照常運作。

1. 在 Ubuntu 終端機進入任一資料夾，執行 `code .`（或在 VS Code 按 `F1` →
   `WSL: Connect to WSL`）。視窗左下角與標題要顯示 `WSL: Ubuntu`。
2. 在擴充功能面板找到 Claude Code，按「Install in WSL: Ubuntu」：擴充在 WSL 裡要另外裝一次。
3. 打開 Claude 面板並登入。

用 Windows 模式開 VS Code（左下角沒有 `WSL`）時，擴充跑在 Windows，讀的是 Windows 端的
`~/.claude`：只能用第 7 節的跟隨模式取得共用規則，不跑同步檢查。preflight 的 `claude` 檢查只看
PATH 上的 CLI，不會反映 VS Code 擴充。

## 4. SSH

WSL 的 `~/.ssh` 跟 Windows 的是分開的。建議在 WSL 產生一把新的 key，不要複製 Windows 的私鑰：
同一把私鑰存在兩處，出事時也沒辦法分開撤銷。

- known_hosts：照 `setup/AGENT-SETUP.md` Step 3，先比對 GitHub 官方公布的指紋，再寫入。
- key：`ssh-keygen -t ed25519 -f ~/.ssh/id_ed25519`。引擎以 `BatchMode` 連線，所以 key
  如果有 passphrase，就必須事先載入 ssh-agent。
- 公鑰要由使用者自己登錄到 GitHub。

## 5. 上線

WSL 裡還沒有 agent 時，最簡單的做法是**在 WSL 裡**開 agent 再說那一句上線指令，後面的流程就跟
一般 Linux 完全相同：

- **用 VS Code**：照第 3 節用 WSL 模式打開 VS Code、裝好擴充，在 Claude 面板裡說：
  「Clone `https://github.com/ChenChiWang/ai-agent-chezmoi`，然後照 `setup/AGENT-SETUP.md`
  把這台機器上線。」
- **用終端機**：先照第 3 節在 WSL 裡安裝並登入 Claude Code CLI，在 Ubuntu 終端機執行 `claude`，
  說同一句話。

agent 會照 `setup/AGENT-SETUP.md` 走 4A（或第一台機器走 4B），然後 Step 5～7。需要 sudo 的步驟
（第 1 節的使用者、第 2 節的 git）與把 SSH 公鑰貼到 GitHub 仍要你自己做。預期結果跟其他平台
相同：`doctor` 沒有 FAIL、`status` 回傳 `NO_CHANGES`、`check` 回傳 `UP_TO_DATE`。

不建議從 Windows 端的 agent 遠端操作 WSL 來上線：可以做到，但要處理第 6 節的引號問題。

## 6. 已知限制

- **兩套 Claude 設定。** 同一台機器上如果 Windows 和 WSL 都在用 Claude Code，兩邊各有一個 `~/.claude`。
  Windows 端可以用第 7 節的跟隨模式只接收規則，或照第 8 節在原生 Windows 也部署引擎（兩邊各自記錄與
  發布，透過同一個私有 remote 同步）。
- **statusLine 需要 Node。** 如果 synced 的 `settings.json` 用 `npx` 啟動 statusLine，
  WSL 內也要有 Node；Claude Code 本身（native 版）不需要 Node。
- **從 Windows 端的 agent 驅動 WSL。** PowerShell 傳給 `wsl -- bash -c '...'` 的引號會被
  改寫，指令常常只執行一半。請把步驟寫成腳本檔，再用 `wsl -d <distro> -- bash -l /mnt/c/.../script.sh`
  執行；`-l` 會讀 `~/.profile`，`~/.local/bin` 才會在 PATH 上。

## 7. 原生 Windows 的跟隨模式

只想讓 Windows 端的 `~/.claude` 拿到同一份規則、不打算在這台記錄或發布時，用跟隨模式：把私有 dotfiles
的內容套用到 Windows 端的 `~/.claude`，讓 Windows 版 Claude Code（包括 Windows 模式的 VS Code）用到一樣
的規則與 skills，不部署引擎。要在這台完整同步就改走第 8 節；兩者不能同時用，跟隨模式看到引擎已部署會停下。

一次性準備（PowerShell）：

1. 安裝 Git for Windows 與 chezmoi（例如 `winget install twpayne.chezmoi`；已測版本為 2.71 系列）。
2. 安裝固定版本的 Gitleaks（核對官方 SHA-256，裝到 `~/.local/bin`，需要時把它加進 PATH）：
   `powershell -ExecutionPolicy Bypass -File setup\install-gitleaks.ps1`
3. `chezmoi init <你的私有 dotfiles remote>`，**不要**執行不帶路徑的 `chezmoi apply`。

每次更新，從公開 repo 的 clone 執行：

```powershell
powershell -ExecutionPolicy Bypass -File setup\windows-follow.ps1
powershell -ExecutionPolicy Bypass -File setup\windows-follow.ps1 -Apply -Expect <預覽印出的 REMOTE_HEAD>
```

- **預覽**只做 `git fetch`：用與引擎相同的方式以 Gitleaks 掃描遠端最新版本，再用匯出的內容顯示
  `~/.claude` 的 diff，不改動 chezmoi source，也不改動 `~/.claude`。
- **套用**必須帶預覽印出的 `REMOTE_HEAD`；遠端在這之間又有新 commit 就拒絕，避免套用沒看過的內容。
  它會 fast-forward source，但 diff、`chezmoi apply --no-tty --recursive ~/.claude` 與最後的確認讀的都是
  掃描過的那份匯出，不是 source 的工作目錄：掃描之後才出現在 source 裡的修改、未追蹤或被忽略的檔案
  不會進到 `~/.claude`。最後確認 `~/.claude` 與那個版本一致、source 的 `HEAD` 就是那個版本、
  且沒有部署 `~/.config/ai-agent`。
- 會停下來的情況：發現可能的秘密（`BLOCKED_SECRET`，只列檔案與規則，不顯示內容）、source 有本地
  修改或有遠端沒有的 commit、`~/.config/ai-agent` 已存在（引擎不能在原生 Windows 執行，請移除）、
  `~/.claude` 裡的檔案在本機被改過（chezmoi 以 EOF 停下，不覆寫）。

不要用不帶路徑的 `chezmoi apply` 或 `chezmoi update`：它們會把引擎部署到 `~/.config/ai-agent`，
這台就變成「有引擎、沒參數檔」，被共用指示當成上線不完整而每次回報。

## 8. 原生 Windows 的完整同步

Windows 版 Claude Code 的 Bash 工具是 Git for Windows 的 Git Bash，`sh ~/.config/ai-agent/bin/sync.sh ...`
在裡面直接可用（`~` 路徑由 MSYS 轉成 Windows 路徑交給原生 Python）。所以上線流程就是
`setup/AGENT-SETUP.md` 的 Step 1～7，差異只有：

1. 工具用 winget 裝（Git、Python 3、chezmoi），Gitleaks 用 `setup/install-gitleaks.ps1`，並把 `~/.local/bin`
   加進 PATH。`preflight.sh` 在 Git Bash 執行，會印 `OK platform: native Windows ... through Git Bash`。
2. 不需要 chezmoi 的 `umask` 設定（NTFS 沒有 mode bits，`doctor` 會回報 not applicable）。
3. 參數檔的路徑用 `C:/Users/you/...` 的形式，寫完後用
   `python3 ~/.config/ai-agent/bin/scan-secrets.py --make-private <檔案或目錄>` 把參數檔與 `plan_dir`
   設成私有（移除繼承的 ACL，只授權使用者、SYSTEM、Administrators）。沒做這一步，每個指令都會以
   `INVALID_CONFIG; icacls ...` 拒絕並印出等價指令。
4. `settings.json` 的四條唯讀權限規則與 POSIX 相同，不用改。

原生 Windows 的語意（見 `docs/sync-v2.md` 平台層）：擁有者與權限以 ACL 判定；重導向包含 junction 與其他
reparse point；快照記錄的是預期模式（source 以 HEAD 為準、target 以 mapping 為準），執行位元由 git 承擔；
暫存區在 `%TEMP%`，每個暫存目錄建立時就設成私有。

依據（見下方驗證紀錄 2026-10-12 與 2027-01-02）：一台實機對真實私有 source 上線、接收引擎更新、發布一次
修改，macOS 與 WSL 收到的內容與執行位元都正確；CI 的 `windows-2025 (native engine)` 自 2027-01-02 起必須通過。
尚未驗證的部分：Codex 與 `agy` 在原生 Windows 當 writer（`agy` 的標準 sandbox 在這台機器上無法執行
Git Bash，開工檢查跑不起來）；`test-layout.py`、`test-migration.py`、`test-offline-status.py` 與 shell 測試
只在 POSIX 執行。

## 驗證紀錄

| 日期 | 環境 | 結果 |
| --- | --- | --- |
| 2026-09-26 | Windows 11 Pro 10.0.26200、WSL2 Ubuntu 24.04.1（kernel 6.18.33.2-microsoft-standard-WSL2）；git 2.55.0（PPA）、chezmoi 2.71.1、Python 3.12.3、Gitleaks 8.30.1、Claude Code 2.1.283；profile `claude`，repository profile `claude-codex`，路徑 4A | preflight 0 fail；`doctor` 13 ok／0 warn／0 fail；`status` `NO_CHANGES`；`check` `UP_TO_DATE`。Codex 與 `tests/session-acceptance.sh` 未驗證 |
| 2026-09-27 | 同上機器的原生 Windows 端；Windows PowerShell 5.1、chezmoi 2.71.0（winget）、Gitleaks 8.30.1 | `setup/windows-follow.ps1` 對真實私有 dotfiles 預覽：遠端 40 個檔案掃描乾淨、`NO_CHANGES`；`.github/ci/test-windows-follow.ps1` 的端對端情境全部通過 |
| 2026-10-09 | 同上機器的原生 Windows 端；Python 3.14、Git 2.46.2、chezmoi 2.71.0、Gitleaks 8.30.1、Windows PowerShell 5.1 與 Git Bash | 引擎對 `%TEMP%` 下的 fixture source 與 bare remote 跑完 `doctor`（14 ok／0 fail）、`status`、`check`、`plan push`、`push`（HEAD 的 `.py` 保持 100755）、`check`（BEHIND 1）、`plan in`、`in`、`status`（NO_CHANGES）；對真實私有 source 的 `status` 只回報缺少的引擎目標；`preflight.sh` 在 Git Bash 0 fail |
| 2026-10-12 | 同上機器的原生 Windows 端；Python 3.13（`python3` 別名）、Git 2.46.2、chezmoi 2.71.0、Gitleaks 8.30.1、Claude Code 與 Codex CLI 0.162.1 都在 PATH；profile `claude-codex`、writer `claude`、`auto_in` false，路徑 4A | 第一次對真實私有 source 與 SSH remote 上線：`preflight.sh` 0 fail；`chezmoi apply --no-tty` 部署引擎；參數檔與 `plan_dir` 用 `--make-private` 設成私有；`doctor` 17 ok／0 warn／0 fail。第一次 `check` 回 `NETWORK_ERROR`：隔離環境下 MSYS `ssh` 找不到 `~/.ssh/id_*`（#47）；修正後 `check` `UP_TO_DATE` |
| 2027-01-02 | 同上機器的原生 Windows 端；Windows 11 Pro 10.0.26300、Python 3.13.14、Git 2.46.2、chezmoi 2.71.0、Gitleaks 8.30.1、Claude Code 2.1.358、Git Bash；profile `claude-codex-agy`、writer `claude`、`auto_in` false | `preflight.sh` 0 fail。`check` `BEHIND 1`：`plan --operation in` 帶到引擎更新（三個 `.py` 與 `dotfiles-sync` 的 `SKILL.md`），四個雜湊與公開版本相同，核准後 `in`；之後 `status` `NO_CHANGES`、`check --force` `UP_TO_DATE`、`doctor` 18 ok／0 warn／0 fail。接著發布一次真實修改：共用指示加一個小節，`plan --operation push`、核准後 `push`；`check --force` `UP_TO_DATE`、`status` `NO_CHANGES`，三個產品的指示檔與 plan 的雜湊相同，`git ls-tree HEAD` 的三個 `.py` 仍是 `100755` |
| 2027-01-02 | 接收上一列從原生 Windows 發布的修改：macOS（Darwin 25.6.0 arm64；Git 2.55.0、chezmoi 2.71.0、Python 3.9.6；profile `claude-codex-agy`） | `check --force` `BEHIND 1`；`plan --operation in` 只含共用指示，三個指示檔的雜湊與原生 Windows 產生的相同；核准後 `in`；`status` `NO_CHANGES`、`check --force` `UP_TO_DATE`、`doctor` 18 ok／0 warn／0 fail；`git ls-tree HEAD` 的三個 `.py` 是 `100755`，部署的三個 `.py` 是 `-rwxr-xr-x` |
| 2027-01-02 | 接收同一個修改：同一台機器的 WSL2 Ubuntu 24.04.1（kernel 6.18.58.1-microsoft-standard-WSL2；Git 2.55.0、chezmoi 2.71.1、Python 3.12.3、Gitleaks 8.30.1、Claude Code 2.1.283、umask `0022`；profile `claude`） | 這台自 2026-10-09 起沒有同步，落後 7 個 commit，其中包含 `agy` 的轉換。舊引擎以 `BLOCKED_OUT_OF_SCOPE_HISTORY` 拒絕整段，沒有任何變更。維護者依 `docs/sync-v2.md`「Upgrading from an engine with the fixed list」核對五個引擎檔的雜湊後手動置換，並把 `repository_profile` 設為 `claude-codex-agy`；之後 `plan --operation in` 列出 7 個 commit 與 3 個 `.claude` 輸出，核准後 `in`；`status` `NO_CHANGES`、`check --force` `UP_TO_DATE`、`doctor` 16 ok／0 warn／0 fail；`~/.claude/CLAUDE.md` 的雜湊與原生 Windows、macOS 相同，沒有建立 `.gemini`；`git ls-tree HEAD` 的三個 `.py` 是 `100755`，部署的三個 `.py` 是 `-rwxr-xr-x` |
| 2026-09-27 | 同上機器；VS Code 1.137.0 以 WSL 模式開啟，WSL 內安裝 Claude Code 擴充 2.1.283（使用擴充自帶的 `native-binary/claude`） | 新對話的第一個工具呼叫就是開工檢查（`NO_CHANGES`、`CHECKED_TODAY`），之後才讀專案；session 紀錄寫在 WSL 的 `~/.claude/projects/` |
