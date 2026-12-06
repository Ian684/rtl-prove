# `rtl-prove` 開發規劃書

> **定位**：零外部依賴的 Verilog RTL 形式化等價性驗證（CEC）、有界模型檢驗（BMC + 反例 VCD 匯出）與 Stuck-At 故障測試向量自動產生（ATPG）引擎（Python 3.10+）。

## 1. 為什麼這個工具比前面更猛？

前面 10 套工具涵蓋靜態規則、時序/面積摘要與離線波形檢查；而 **`rtl-prove`** 直接把 EDA 最核心的 **形式化驗證（Formal Verification）與 ATPG 演算法**用純 Python 標準函式庫從零打造出來：

1. **內建 Tseitin AIG + DPLL SAT 求解器（`sat.py`）**
   - 免裝 Z3 / SymbiYosys / Yosys，直接在純 Python 內完成 Unit Propagation 與衝突回溯求解。
2. **Verilog Bit-Blaster（`verilog_ir.py`）**
   - 將組合邏輯與時序邏輯（`assign`、`always @(*)`、`always @(posedge clk)`、`if/else`、`case`、加減法器、比較器、移位、切片與串接）展開成位元級布林電路（Bit-Vector AIG）。
3. **三大核心引擎（`engines.py`）**
   - **`equiv`（Formal Equivalence Checking, CEC）**：對兩份 Verilog 實作建立 Miter 電路，用 SAT 在數學上對全部 $2^N$ 種輸入組合證明等價（`Q.E.D.`），或給出精確反例。
   - **`bmc`（Bounded Model Checking）**：將時序電路展開 $K$ 個時鐘週期，驗證安全不變量；一旦違反就還原逐拍反例並匯出 **`.vcd` 波形檔**（可直接丟進 `wave-assert` 或 GTKWave）。
   - **`atpg`（Stuck-At Fault ATPG）**：自動對輸出與內部節點注入 Stuck-At-0 / Stuck-At-1 故障，用 SAT 求解最小測試向量並統計故障覆蓋率（Fault Coverage %）。
