# 湖南英语写作打卡成绩册

[查询每日成绩](https://pigai.cheese.ink/) · [GitHub](https://github.com/JustLikeCheese/pigai-scores) · [Gitee](https://gitee.com/a-cheese/pigai-scores)

学生填写学号后两位、批改网手机号和密码后，日历按天显示本人的最高分，左右箭头可以跨月、跨年。每个手机号只能成功提交一次。管理员使用专属链接查看已提交的同学的成绩，按月份筛选、预览并下载 Excel。查分服务独立运行，不会代写、提交或修改作文。

## 成绩来源

程序分页读取「我的作文」中已完成的记录，按题号匹配湖南写作比赛的题目。同一篇作文提交多次时，程序还会读取其历史版本，取当天可见的已出分版本中的最高分。批改网展示的版本数可能少于提交次数，未公开的版本不补零。自测和其他作业不参与统计。待出分计入打卡天数，不计入均分，零分正常计入。

## 数据与权限

- `POST /api/scores` 只接受同源 JSON 请求，按行返回查询进度和本次账号的成绩。登录凭据和会话仅在当次请求使用，不写入数据库或应用日志。不要在代理、监控或调试工具里记录请求体。
- 班级名单仅在服务端保存。学号后两位用于匹配姓名，保留开头的零。尾号不能证明提交者的身份，学生页面不会返回名单、姓名和完整学号。
- 完整查到打卡记录后，SQLite 保存匹配出的姓名、比赛日期、每日最高分、提交时间以及用于去重的手机号带密钥摘要。再次提交相同手机号时，系统在联系批改网前返回“该手机号已提交”，不返回已存成绩或覆盖记录。这意味着知道手机号的人可以判断该号码是否已提交。查询失败或没有记录时可重试。
- `GET /api/class` 由服务端验证管理员凭据。专属链接包含访问权限，持有者可以读取和下载全班成绩。链接使用 URL 片段，浏览器通过请求头传递凭据。请勿把链接、数据库或系统凭据提交到仓库。
- 管理员页面每 10 秒检查数据更新。预览和导出均在浏览器本地进行，Excel 只包含姓名、打卡天数、均分和各日分数。

## 运行与部署

使用 Python 3.11 以上版本和 SQLite 3.38 以上版本。前端是静态 HTML、CSS 和 JavaScript，无需构建。

```sh
python3 -m pip install -r requirements.txt
python3 backend/test_scores.py
```

生产示例使用 Linux、systemd、Gunicorn 和 OpenResty。先安装系统的 Python Requests 与 Gunicorn，或将服务文件里的 Python 路径改为虚拟环境路径。

1. 将 `backend/` 下的 Python 模块安装到 `/opt/pigai-scores/`，将 `web/` 下的文件部署到站点静态目录。数据库由 systemd 在 `/var/lib/pigai-scores/` 下管理。
2. 在服务器上生成管理员凭据。重复部署时保留原文件。轮换凭据后需要重启服务。
3. 安装 `deploy/pigai-scores.service`，执行 `systemctl daemon-reload` 和 `systemctl enable --now pigai-scores`。后端仅监听本机 8791 端口。
4. 在服务器上用 `python3 /opt/pigai-scores/score_board.py` 从标准输入导入一个班的 UTF-8 CSV。每行依次是完整学号和姓名，无表头。学号末两位必须在班内唯一。重复导入相同名单不会清空成绩。请通过安全管道传入数据，避免将名单放进项目目录、网页静态目录或命令行参数。
5. 按实际域名、静态目录和证书路径调整 `deploy/pigai.cheese.ink.conf`。使用其他域名时，同时通过服务的 `PIGAI_ORIGIN` 环境变量指定 HTTPS 来源，不加结尾斜杠。检查配置后重载 OpenResty。

```sh
install -d -m 700 /etc/pigai-scores
if [ ! -s /etc/pigai-scores/admin_token ]; then
    (umask 077; python3 -c 'import secrets; print(secrets.token_urlsafe(12))' > /etc/pigai-scores/admin_token)
fi
```

管理员入口是站点根地址后追加 `#` 和文件内的 16 位随机值。缺少授权时班级接口返回 403。

## 开源许可

[MIT](LICENSE)。许可仅适用于项目源码，不包含成绩数据和第三方平台内容。
