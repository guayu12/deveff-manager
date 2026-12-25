# DevEff Manager Linux 运行与发布

Linux aarch64 以当前部署用户运行。应用、离线基础环境、办公室 Chrome 扩展分别交付。常规发布只交付应用 ZIP，继续使用本机匹配的共享环境。新装或环境标识变化时先准备对应基础环境。扩展按[推送手册](shenbing-push.md)独立安装和配置。

## 实例目录

```text
BASE/
  deveff
  current -> releases/<version>
  releases/<version>/python -> ../../runtimes/<runtime-id>/python
  runtimes/<runtime-id>/python/
  incoming/
  config/deveff.env
  data/deveff-linux.db
  backups/
  run/
  logs/
```

`BASE` 是当前用户拥有的绝对路径，使用同一块本机文件系统。安装根脚本后，每次登录可直接从 `BASE` 执行 `./deveff start|stop|restart|status|backup-db`。启动进程脱离终端，机器重启后手动启动。发布目录准备后按版本保留，配置、SQLite、运行记录和日志统一外置。旧 rc2 可保留其原有 `python/`，供应用回退。

服务配置见 `BASE/config/deveff.env`。`DEVEFF_ORIGIN` 使用浏览器实际访问的完整地址，`DEVEFF_BIND_HOST` 使用对应监听地址。默认接口监听 `127.0.0.1:8000`。可信证书可通过 `DEVEFF_TLS_CERT` 和 `DEVEFF_TLS_KEY` 配置，HTTP 内网直连时凭据与会话通过 HTTP 传输。`DATABASE_URL` 可使用 `sqlite:////绝对路径/deveff-linux.db` 指定独立的本地库。正式实例使用 `DEVEFF_ENV=production`。

macOS 源码开发仍使用 `./scripts/deveff.sh`，默认选择 `backend/.venv/bin/python`。隔离测试可设置 `DEVEFF_STATE_DIR`、`DEVEFF_ENV_FILE` 和 `DEVEFF_PYTHON`。

## 校验并准备应用

在 Linux 部署账号下执行。将示例 `BASE` 和 `VERSION` 换成本次参数，先用交接给出的 SHA-256 核对上传的 ZIP。把 ZIP 放入 `BASE/incoming/`。

```sh
BASE=/absolute/path/to/deveff
VERSION=0.1.0-rc3
umask 077
mkdir -p "$BASE/incoming" "$BASE/config" "$BASE/data" "$BASE/backups" "$BASE/logs"
stage=$(mktemp -d "$BASE/incoming/app.XXXXXX")
zip="$BASE/incoming/deveff-$VERSION-app.zip"
sha256sum "$zip"
```

核对外包摘要后继续。外层和内层校验均须通过。

```sh
unzip -q "$zip" -d "$stage" &&
(cd "$stage" && sha256sum -c SHA256SUMS) &&
tar -xzf "$stage/deveff-$VERSION-linux-aarch64-app.tar.gz" -C "$stage" &&
(cd "$stage/$VERSION" && sha256sum -c SHA256SUMS)
```

有匹配共享环境时直接准备应用。

```sh
sh "$stage/$VERSION/scripts/prepare-linux-release.sh" "$BASE"
```

首次从已装 rc2 拆分时，在上面命令中附上 rc2 已装的 `python/`。脚本复制到新共享目录，以 Linux aarch64 CPython 3.12.16、21 项确切版本，以及解释器、依赖和模块的实际定位做校验。每个新版本以自己的 `python` 链接引用共享环境。两个准备入口都拒绝覆盖已有版本，准备阶段保留 `current` 和服务进程。

```sh
sh "$stage/$VERSION/scripts/prepare-linux-release.sh" "$BASE" \
  "$BASE/releases/0.1.0-rc2/python"
```

首次安装根脚本时执行下列命令。若根目录已有 RDMC-014 试行脚本，核对来源后保存在 `backups/`，再通过同一目录的临时文件替换为包内正式脚本。后续版本继续用现有正式根脚本。

```sh
test ! -e "$BASE/deveff" && test ! -L "$BASE/deveff" &&
install -m 700 "$BASE/releases/$VERSION/deveff" "$BASE/deveff"
```

## 新装或换共享环境

按应用中的 `RUNTIME.json` 取 `runtime_id`。只有新装、缺少匹配环境或锁发生变化时才需要环境包。交接时单独核对环境 tar.gz 的 SHA-256。解压到普通暂存目录，安装器核对包内摘要并从随包 wheels 离线安装，校验后发布到 `runtimes/`。同 ID 已存在时拒绝覆盖。升级环境会得到新 ID，旧环境继续供旧应用版本回退。

```sh
RUNTIME_ID='replace-with-runtime-id'
rt_stage=$(mktemp -d "$BASE/incoming/runtime.XXXXXX")
tar -xzf "$BASE/incoming/deveff-$RUNTIME_ID.tar.gz" -C "$rt_stage" &&
sh "$rt_stage/$RUNTIME_ID/scripts/install-linux-runtime.sh" "$BASE"
```

环境安装成功后执行普通应用准备步骤。

## 停服、备份和切换

空实例完成配置和选版后用 `./deveff init` 建库、创建 `admin`，初始口令仅在交互终端显示一次。存量实例采用以下步骤。首次提测迁移从 `20261218_0001` 升到 `20261224_0002`，新增可空的 `requirements.actual_test_at`。存量库使用 `migrate`，禁止运行 `init`。

先记录旧 `current`，停止该实例，然后备份。等待 `backup-db` 成功并记录输出的路径。备份发布前由应用验证 SQLite 完整性与外键。

```sh
cd "$BASE"
old=$(readlink current)
./deveff stop &&
./deveff backup-db
```

校验备份成功后选版并迁移。以下 `select_release` 仅用于当前维护窗口。`mv -Tf` 在 Linux 原子替换 `current` 链接，根脚本固定本次调用选中的物理版本。空实例调用 `select_release` 首次选版，随后执行 `./deveff init` 和 `./deveff start`。

```sh
select_release() (
    next=$(mktemp -d "$BASE/.current.XXXXXX") || exit 1
    trap 'rm -rf -- "$next"' EXIT
    ln -s "$1" "$next/current" && mv -Tf -- "$next/current" "$BASE/current"
)
select_release "releases/$VERSION" &&
./deveff migrate &&
./deveff start &&
./deveff status
```

检查已配置服务地址的 `/api/v1/health`、首页和前端资源，登录后核对存量需求和时间轴，再恢复业务写入。新版本启动失败或需回退时，停新版本，选回记录的旧链接，再启动、验状态与健康。rc2 可在同一份已升库上运行，保留新增列和升级后写入。此回退不执行数据库降级。

```sh
./deveff stop &&
select_release "$old" &&
./deveff start &&
./deveff status
```

`./deveff backup-db` 也支持在线备份，或附加一个尚不存在的绝对目标文件路径。要做独立恢复核验，将备份复制到临时实例的 `data/deveff-linux.db`，对恢复副本清除 `sessions` 并使用独立端口。检查完整性、外键、账号、需求、镜像、合并候选和事件。应用回退继续使用当前数据库，若需恢复旧备份须另行确认备份之后写入的处理方式。

## 本地构建与分包

在 macOS 从冻结源码构建。先在隔离目录建立前端工作副本，使用匹配锁文件的 Node 依赖执行 `npm run build`。将其 `dist/` 作为应用打包输入。输出使用空暂存目录，校验完实包后只交付对应制品。

```sh
python3 scripts/package_linux_release.py --version 0.1.0-rc3 \
  --dist "$DIST" --output "$OUT"
python3 scripts/package_linux_release.py --kind office --version 0.1.0-rc3 \
  --output "$OUT"
python3 scripts/package_linux_release.py --kind runtime --python-archive "$PYTHON_ARCHIVE" \
  --wheelhouse "$WHEELHOUSE" --output "$OUT"
```

一般应用发布只执行第一条。应用包包含预建前端、后端、现有迁移、管理脚本、运行说明、兼容描述和摘要。构建器将应用的 `backend/requirements-runtime.txt` 与 `scripts/linux-runtime-lock.txt` 逐项核对。环境包使用 `scripts/linux-runtime-build.json` 指定的可移植 Python 和锁中精确匹配的 wheels，更新依赖或 Python 时同步更新这两份环境输入，先验环境包再构建匹配应用包。`RUNTIME.json` 中 ID 绑定平台、解释器及锁摘要，每个应用仅接受对应环境。办公室扩展 ZIP 使用通用站点占位，由办公室机器按其独立手册生成配置。
