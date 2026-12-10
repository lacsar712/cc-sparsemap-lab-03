# cc-sparsemap-lab

稀疏映射台（系统与存储 · 稀疏区段与 LBA 映射）。

- 栈：FastAPI + Uvicorn，多页 HTML，左侧钢青导航轨，SQLite
- 登录：用户名 admin，密码 admin123
- 端口：15100
- 主链：卷册登记 → 区段分配 → 打洞回收 → 区段日志提交 → 校验扫描 → 快照钉 → 升正放行
- 扇区 512 字节，区段和打洞默认粒度都是 8 扇区；正式粒度落库在 `alignment_policy` 表，可在区段分配页策略抽屉按流程改写

## 打洞运行锁（PUN-RUN）与粒度冻结

- 任一打洞记录置「运行中」即挂上 **PUN-RUN 运行锁**，锁态随 SQLite 持久化；停机重启或不停服热修后闸门依旧有效，停机改参不认账
- 运行锁期间正式对齐粒度只读：
  - 区段分配页策略抽屉冻结输入并给出拒因（后端服务层才是硬闸门，只冻前台拦不住绕过请求）
  - 打洞回收详情页显示运行锁徽与冻结粒度
  - 区段日志提交进度卡片只显「禁止提交」拒因，不亮可提交假绿；闭洞后才转可推进绿灯，两态互斥
- 改参带 `revision` 版本号做乐观并发控制：两名值班员在不同终端同版本争抢时，后提交方返回 409 `revision_conflict`，正式边值不会被互相覆盖
- 改参还需通过账实对账：旧粒度下合格的区段/打洞在新粒度下失配即 409 `unaligned_history`，影子粒度当不成正式
- 拒绝码：`run_locked`（活跑改参/提交）、`revision_conflict`（争用）、`unaligned_history`（账实对不齐），均以 HTTP 409 返回

```powershell
cd claude-workspace/cc-sparsemap-lab
docker compose up -d --build
```

打开 http://127.0.0.1:15100/login

自检：

```powershell
python ../scripts/_baseline_thickness.py cc-sparsemap-lab
python ../scripts/_smoke_lab_access.py --dir .
```

后端测试（运行锁、假绿拦截、争用、账实对账、HTTP 409）：

```powershell
python -m pytest tests/ -q
```
