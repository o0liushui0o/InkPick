# Linux 开机自启动（systemd）

InkPick 的 compose 已为 `db` 和 `inkpick` 容器设置 `restart: unless-stopped`。只要 Docker 服务本身开机启动，已有容器通常就会随 Docker 自动启动；但为了确保 `docker compose up -d` 在开机后一定执行（尤其是容器被删除、挂载盘尚未就绪或 compose 项目未启动过），建议再装一个 systemd 服务。

下面的示例假设 compose 文件目录是 `/opt/inkpick`。请把 `WorkingDirectory` 改成你的实际目录（也就是 `docker-compose.yml` 所在目录）。

```ini
[Unit]
Description=InkPick (Docker Compose)
Documentation=https://github.com/o0liushui0o/InkPick
Requires=docker.service
After=docker.service network-online.target local-fs.target
Wants=network-online.target
# 相册 bind mount 在独立/网络挂载上时，取消注释并改成你的宿主机路径：
# RequiresMountsFor=/tmp/zfsv3/sata11/15589666991/data/流水/diting相册备份 /zspace/extdev/10.25.67.230@19798/阿里云盘Open/李惠聪相册备份

[Service]
Type=oneshot
RemainAfterExit=yes
WorkingDirectory=/opt/inkpick
ExecStartPre=/usr/bin/docker compose config -q
ExecStart=/usr/bin/docker compose up -d
ExecStop=/usr/bin/docker compose stop
TimeoutStartSec=0

[Install]
WantedBy=multi-user.target
```

安装：

```bash
# 1. 确认 Docker 本身也开机启动
sudo systemctl enable --now docker

# 2. 安装 InkPick 的 systemd 服务（把 WorkingDirectory 改成你的 compose 目录）
sudo cp /opt/inkpick/deploy/inkpick.service.example /etc/systemd/system/inkpick.service
sudo nano /etc/systemd/system/inkpick.service
sudo systemctl daemon-reload
sudo systemctl enable --now inkpick.service

# 3. 检查
systemctl status inkpick.service
docker compose -f /opt/inkpick/docker-compose.yml ps
journalctl -u inkpick.service -n 100 --no-pager
```

说明：

- 你的 compose 已经有 `restart: unless-stopped`，所以**不要**再把容器改成 `restart: always`；两者叠加没有额外收益，而且会让手动 `docker compose stop` 的行为不直观。
- `ExecStop` 使用 `docker compose stop` 而不是 `down`，停止 systemd 服务不会删除容器和网络，下次启动更快。
- `RequiresMountsFor` 是防止开机时相册目录还没挂载好就启动；请只填写实际需要等待的挂载路径。网络盘建议配合 `network-online.target`，必要时再确认挂载 unit 的 `_netdev`/`nofail` 配置。
- 如果 compose 文件不在 `/opt/inkpick`，只改 `WorkingDirectory`；`ExecStart`/`ExecStop` 中的 `docker compose` 会自动读取该目录下的 `docker-compose.yml`（或 `compose.yaml`）。
- 如果你使用旧版 `docker-compose` v1，把 `/usr/bin/docker compose` 换成 `/usr/bin/docker-compose`。
- 如果系统不是 systemd（Synology DSM、TrueNAS 等使用各自的服务管理器），它们的开机任务配置方式不同；最省事的是确认 Docker 服务已启用，并依赖 compose 的 `restart: unless-stopped`。
