# Streaming HMAC / SHA-256 Cryptographic Engine Specification (`hmac_sha256_top`)

## 1. Functional Summary

`hmac_sha256_top` is a streaming cryptographic hashing and message-authentication hardware engine implementing **NIST FIPS 180-4 SHA-256** (`hmac_en_i == 1'b0`) and **IETF RFC 2104 / FIPS 198-1 HMAC-SHA-256** (`hmac_en_i == 1'b1`) with a 512-bit key block, big-endian 32-bit streaming message input supporting arbitrary byte-enable masking (`msg_mask_i`), internal sub-word byte coalescing and message FIFO buffering (`MSG_FIFO_DEPTH`), automatic FIPS 180-4 bit-length padding, and two-pass inner/outer HMAC sequencing.

---

## 2. Top-Level Module Interface

```systemverilog
module hmac_sha256_top #(
    parameter int unsigned MSG_FIFO_DEPTH = 16,
    parameter bit          MULTIMODE_EN   = 1'b0
) (
    input  logic          clk_i,
    input  logic          rst_ni,

    // Session configuration & 1-cycle control pulses
    input  logic          sha_en_i,
    input  logic          hmac_en_i,
    input  logic [511:0]  secret_key_i,
    input  logic          hash_start_i,
    input  logic          hash_process_i,
    input  logic          abort_i,

    // Big-endian streaming message input ([31:24] is first byte, msg_mask_i[3] its enable)
    input  logic          msg_valid_i,
    output logic          msg_ready_o,
    input  logic [31:0]   msg_data_i,
    input  logic [3:0]    msg_mask_i,

    // Status & 256-bit big-endian digest output (digest_o[255:224] = H0 .. digest_o[31:0] = H7)
    output logic          hash_done_o,
    output logic          idle_o,
    output logic [255:0]  digest_o
);
```

> **Parameter Note**: `MSG_FIFO_DEPTH` (`>= 2`) configures internal 32-bit message FIFO buffering capacity. `MULTIMODE_EN` is reserved for interface compatibility (always `1'b0` in SHA-256 configuration).

---

## 3. Session Protocol & Cycle-Accurate Handshaking

### 3.1 Reset, Enable, and Abort
- **`rst_ni` (Active-Low Asynchronous Reset)**: When `rst_ni == 1'b0`, all internal FSMs, packers, FIFOs, bit-length counters, and digest registers reset asynchronously (`hash_done_o = 1'b0`, `digest_o = '0`).
- **`sha_en_i` (Engine Enable)**: Must be driven `1'b1` throughout an active SHA-256 or HMAC session. When `sha_en_i == 1'b0`, `msg_ready_o` is `1'b0` and internal SHA state/digest clears.
- **`abort_i` (Active-High Synchronous Abort)**: A 1-cycle pulse synchronously flushes any partial packed bytes, message FIFO entries, and active SHA/HMAC FSM state, returning the engine to idle without asserting `hash_done_o`.

### 3.2 Starting a Hashing Session (`hash_start_i`)
- A session begins when `hash_start_i == 1'b1` at `posedge clk_i` (1-cycle pulse while `sha_en_i == 1'b1` and `abort_i == 1'b0`).
- Configuration inputs `hmac_en_i` and `secret_key_i[511:0]` are valid on the `hash_start_i` cycle and held stable by the caller until `hash_done_o`:
  - `hmac_en_i == 1'b0`: Raw **SHA-256** mode (`secret_key_i` is ignored).
  - `hmac_en_i == 1'b1`: **HMAC-SHA-256** mode using the 64-byte (512-bit) big-endian key block `K0 = secret_key_i[511:0]`, where byte `b` (`0 <= b < 64`) is `K0[b] = secret_key_i[511 - 8*b -: 8]`. (Keys shorter than 64 bytes are already right-padded with `0x00` in the lower bits of `secret_key_i` by the caller.)
- `hash_start_i` resets the session user-message bit counter `L_msg` to `64'd0`.

### 3.3 Big-Endian Streaming Message Input & Sub-Word Byte Coalescing
- Between `hash_start_i` and `hash_process_i`, the caller streams zero or more message beats over `msg_valid_i` / `msg_ready_o` (`msg_valid_i`, `msg_data_i`, and `msg_mask_i` remain stable while `msg_valid_i && !msg_ready_o`).
- Each accepted beat (`msg_valid_i && msg_ready_o` at `posedge clk_i`) supplies 0 to 4 enabled bytes ordered from MSB lane `3` down to LSB lane `0`:

| Lane | Data Slice | Mask Bit | Appended Order |
| --- | --- | --- | --- |
| `3` (first) | `msg_data_i[31:24]` | `msg_mask_i[3]` | 1st if `msg_mask_i[3] == 1'b1` |
| `2` | `msg_data_i[23:16]` | `msg_mask_i[2]` | 2nd if `msg_mask_i[2] == 1'b1` |
| `1` | `msg_data_i[15:8]` | `msg_mask_i[1]` | 3rd if `msg_mask_i[1] == 1'b1` |
| `0` (last) | `msg_data_i[7:0]` | `msg_mask_i[0]` | 4th if `msg_mask_i[0] == 1'b1` |

- **Arbitrary Sub-Word Coalescing**: Enabled bytes from consecutive beats are packed seamlessly into a contiguous byte stream `M[0 .. N_bytes-1]` regardless of alignment (for example, a 3-byte beat with `msg_mask_i = 4'b1110` mid-message followed by 4-byte beats `msg_mask_i = 4'b1111` concatenates without gaps).
- Each accepted beat increments `L_msg` by `8 * (msg_mask_i[3] + msg_mask_i[2] + msg_mask_i[1] + msg_mask_i[0])` bits.
- **Empty Message Support**: Zero beats may be sent between `hash_start_i` and `hash_process_i` (`N_bytes = 0`, `L_msg = 0`).
- **Backpressure (`msg_ready_o`)**: The engine may deassert `msg_ready_o` whenever its internal packer/FIFO is full or while injecting internal HMAC key/digest words into the SHA-256 datapath.

### 3.4 Finalization (`hash_process_i`) and Digest Output (`hash_done_o`, `digest_o`, `idle_o`)
- After the final message beat has handshook (with `msg_valid_i` deasserted to `1'b0`), the caller pulses `hash_process_i = 1'b1` for 1 clock cycle.
- Upon `hash_process_i`, the engine flushes any buffered partial word, appends FIPS 180-4 SHA-256 padding, finishes all compression blocks (plus the outer key-pad + inner-digest pass when `hmac_en_i == 1'b1`), and asserts `hash_done_o = 1'b1` for **1 clock cycle**.
- On the clock cycle when `hash_done_o == 1'b1` (and continuing steadily thereafter until the next `hash_start_i`, `abort_i`, or `!sha_en_i`), `digest_o[255:0]` must present the final 256-bit big-endian digest:
  `digest_o = {H0, H1, H2, H3, H4, H5, H6, H7}`
  where `digest_o[255:224] = H0` and `digest_o[31:0] = H7`.
- `idle_o` is `1'b1` when no partial bytes, FIFO entries, or SHA/HMAC state-machine operations are active.

---

## 4. Cryptographic Algorithm Specification

### 4.1 FIPS 180-4 SHA-256(`X`)
Given an arbitrary byte string `X` of length `L = 8 * |X|` bits (`0 <= L < 2^64`):

1. **Message Padding**:
   - Append byte `8'h80` (`1` bit followed by seven `0` bits).
   - Append `k` zero bytes (`8'h00`) where `k` is the smallest non-negative integer such that `(|X| + 1 + k) % 64 == 56` (note: when `|X| % 64 >= 56`, padding spans into an extra 64-byte block!).
   - Append the 64-bit unsigned bit-length `L` as 8 big-endian bytes (`L[63:56]` first .. `L[7:0]` last).
   - Partition the padded byte stream into `N` 512-bit (64-byte) blocks `B^{(0)}, ..., B^{(N-1)}`, where each block consists of sixteen big-endian 32-bit words `M_0 .. M_{15}` (`M_t = {block_byte[4t], block_byte[4t+1], block_byte[4t+2], block_byte[4t+3]}`).

2. **Initial Hash State (`H0..H7`)**:
   ```text
   H0 = 32'h6a09e667    H4 = 32'h510e527f
   H1 = 32'hbb67ae85    H5 = 32'h9b05688c
   H2 = 32'h3c6ef372    H6 = 32'h1f83d9ab
   H3 = 32'ha54ff53a    H7 = 32'h5be0cd19
   ```

3. **Round Constants `K[0..63]`**:
   ```text
   32'h428a2f98, 32'h71374491, 32'hb5c0fbcf, 32'he9b5dba5, 32'h3956c25b, 32'h59f111f1, 32'h923f82a4, 32'hab1c5ed5,
   32'hd807aa98, 32'h12835b01, 32'h243185be, 32'h550c7dc3, 32'h72be5d74, 32'h80deb1fe, 32'h9bdc06a7, 32'hc19bf174,
   32'he49b69c1, 32'hefbe4786, 32'h0fc19dc6, 32'h240ca1cc, 32'h2de92c6f, 32'h4a7484aa, 32'h5cb0a9dc, 32'h76f988da,
   32'h983e5152, 32'ha831c66d, 32'hb00327c8, 32'hbf597fc7, 32'hc6e00bf3, 32'hd5a79147, 32'h06ca6351, 32'h14292967,
   32'h27b70a85, 32'h2e1b2138, 32'h4d2c6dfc, 32'h53380d13, 32'h650a7354, 32'h766a0abb, 32'h81c2c92e, 32'h92722c85,
   32'ha2bfe8a1, 32'ha81a664b, 32'hc24b8b70, 32'hc76c51a3, 32'hd192e819, 32'hd6990624, 32'hf40e3585, 32'h106aa070,
   32'h19a4c116, 32'h1e376c08, 32'h2748774c, 32'h34b0bcb5, 32'h391c0cb3, 32'h4ed8aa4a, 32'h5b9cca4f, 32'h682e6ff3,
   32'h748f82ee, 32'h78a5636f, 32'h84c87814, 32'h8cc70208, 32'h90befffa, 32'ha4506ceb, 32'hbef9a3f7, 32'hc67178f2
   ```

4. **Bitwise Helper Functions** (on 32-bit words, where `ROTR(x, n) = (x >> n) | (x << (32 - n))` and `SHR(x, n) = x >> n`):
   - `Ch(x, y, z)  = (x & y) ^ (~x & z)`
   - `Maj(x, y, z) = (x & y) ^ (x & z) ^ (y & z)`
   - `Sigma0(x)    = ROTR(x, 2)  ^ ROTR(x, 13) ^ ROTR(x, 22)`
   - `Sigma1(x)    = ROTR(x, 6)  ^ ROTR(x, 11) ^ ROTR(x, 25)`
   - `sigma0(x)    = ROTR(x, 7)  ^ ROTR(x, 18) ^ SHR(x, 3)`
   - `sigma1(x)    = ROTR(x, 17) ^ ROTR(x, 19) ^ SHR(x, 10)`

5. **Per-Block Compression** (modulo `2^32` addition throughout):
   - Message schedule `W[0..63]`:
     - For `0 <= t <= 15`: `W[t] = M_t`
     - For `16 <= t <= 63`: `W[t] = sigma1(W[t-2]) + W[t-7] + sigma0(W[t-15]) + W[t-16]`
   - Working variables `(a, b, c, d, e, f, g, h) = (H0, H1, H2, H3, H4, H5, H6, H7)`.
   - For `t = 0` to `63`:
     - `T1 = h + Sigma1(e) + Ch(e, f, g) + K[t] + W[t]`
     - `T2 = Sigma0(a) + Maj(a, b, c)`
     - `(a, b, c, d, e, f, g, h) = (T1 + T2, a, b, c, d + T1, e, f, g)`
   - Update `(H0, H1, H2, H3, H4, H5, H6, H7) = (H0+a, H1+b, H2+c, H3+d, H4+e, H5+f, H6+g, H7+h)`.
   - After block `N - 1`, output `SHA256(X) = {H0, H1, H2, H3, H4, H5, H6, H7}` (256 bits / 32 big-endian bytes).

### 4.2 RFC 2104 / FIPS 198-1 HMAC-SHA-256(`K0`, `M`)
When `hmac_en_i == 1'b1`, with `K0 = secret_key_i[511:0]` (64 bytes), `ipad = {64{8'h36}}` (`512'h3636...36`), and `opad = {64{8'h5c}}` (`512'h5c5c...5c`):
1. **Inner Hash**: `D_in = SHA256( (K0 ^ ipad) || M )` (total unpadded inner length = `512 + L_msg` bits).
2. **Outer Hash**: `digest_o = SHA256( (K0 ^ opad) || D_in )` (total unpadded outer length = `512 + 256 = 768` bits).
