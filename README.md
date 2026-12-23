# AI Box 助手盒子 — Home Assistant integration

讓「助手盒子」家用語音機器人透過你家的 Home Assistant 控制你勾選的裝置。
HA 主動連到助手盒子服務（WebSocket），**不用開 port、不用外送 HA 權杖**。

## 安裝（HACS）

1. HACS → 右上角選單 → **自訂儲存庫**，填 `https://github.com/ai-program-world/ha-aibox`，類別選 **Integration**。
2. 在 HACS 搜尋「AI Box 助手盒子」安裝，重新啟動 Home Assistant。
3. **設定 → 裝置與服務 → 新增整合 →「AI Box 助手盒子」**，輸入助手盒子後台給的綁定碼。
4. 在整合的 **設定選項** 勾選要讓助手盒子使用的實體。只有勾選的實體看得到、控制得到。

手動安裝：把 `custom_components/aibox` 複製到 HA 的 `config/custom_components/`，重新啟動。

## 安全

- 門鎖、車庫門、保全等裝置，助手盒子一定會先口頭確認才執行。
- 整合只接受每類裝置固定的幾個動作，且一次只能控制一個已公開的實體。
- 服務網址必須是 `https://`、通道必須是 `wss://`。

## 開發

這個 repo 由 [ai-program-world/assistance](https://github.com/ai-program-world/assistance) 的
`integrations/ha-aibox/` 同步發佈；程式修改、測試與設計文件都在那邊
（`docs/reference/components/ha-aibox.md`、`docs/reference/architecture/ha-tunnel.md`）。

---

Lets the **AI Box** family voice robot control the Home Assistant entities you choose. Home Assistant
connects out to the AI Box service over a WebSocket, so no port forwarding and no HA token leaves
your home. Install through HACS as a custom repository (category: Integration), add the
"AI Box 助手盒子" integration with the binding code from the AI Box console, then pick the
exposed entities in its options.
