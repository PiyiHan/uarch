`timescale 1ns / 1ps

// Self-checking cryptographic verification testbench for OpenTitan HMAC/SHA-256 (hmac_sha256_top).
// Verifies official NIST FIPS 180-4 SHA-256 and IETF RFC 4231 HMAC-SHA-256 standard test vectors:
//   1. SHA-256("")            — Empty message padding
//   2. SHA-256("abc")         — Single-block 3-byte sub-word masked write
//   3. SHA-256(56B alphabet)  — Multi-block 448-bit padding rollover boundary
//   4. HMAC-SHA256 RFC 4231 Case 1 (20B key 0x0b..0b, "Hi There")
//   5. HMAC-SHA256 RFC 4231 Case 2 (key "Jefe", "what do ya want for nothing?")
//   6. HMAC-SHA256 RFC 4231 Case 3 (20B key 0xaa..aa, 50B data 0xdd..dd)
module tb_opentitan_hmac;
    logic         clk            = 1'b0;
    logic         rst_n          = 1'b0;
    logic         sha_en         = 1'b0;
    logic         hmac_en        = 1'b0;
    logic [511:0] secret_key     = '0;
    logic         hash_start     = 1'b0;
    logic         hash_process   = 1'b0;
    logic         abort          = 1'b0;
    logic         msg_valid      = 1'b0;
    logic         msg_ready;
    logic [31:0]  msg_data       = '0;
    logic [3:0]   msg_mask       = '0;
    logic         hash_done;
    logic         idle;
    logic [255:0] digest;

    hmac_sha256_top #(
        .MSG_FIFO_DEPTH(16),
        .MULTIMODE_EN(1'b0)
    ) dut (
        .clk_i(clk),
        .rst_ni(rst_n),
        .sha_en_i(sha_en),
        .hmac_en_i(hmac_en),
        .secret_key_i(secret_key),
        .hash_start_i(hash_start),
        .hash_process_i(hash_process),
        .abort_i(abort),
        .msg_valid_i(msg_valid),
        .msg_ready_o(msg_ready),
        .msg_data_i(msg_data),
        .msg_mask_i(msg_mask),
        .hash_done_o(hash_done),
        .idle_o(idle),
        .digest_o(digest)
    );

    always #5 clk = ~clk;

    int sim_cycles = 0;
    int vectors_passed = 0;
    always @(posedge clk) sim_cycles <= sim_cycles + 1;

    logic [7:0] msg_buf [0:255];

    task automatic run_hash_vector(
        input string        label,
        input bit           use_hmac,
        input logic [511:0] key_512,
        input int           msg_len_bytes,
        input logic [255:0] expected_digest
    );
        int pos, timeout;
        bit accepted, saw_done;

        @(posedge clk);
        #1;
        sha_en     = 1'b1;
        hmac_en    = use_hmac;
        secret_key = key_512;
        hash_start = 1'b1;
        @(posedge clk);
        #1;
        hash_start = 1'b0;

        pos = 0;
        while (pos < msg_len_bytes) begin
            logic [31:0] w = '0;
            logic [3:0]  m = '0;
            int rem = msg_len_bytes - pos;
            int chunk = (rem >= 4) ? 4 : rem;
            // Test partial sub-word packing too: on pos==4 if rem>=5, send 3 bytes once
            if (pos == 4 && rem >= 5) chunk = 3;

            for (int b = 0; b < chunk; b++) begin
                w[(3 - b)*8 +: 8] = msg_buf[pos + b];
                m[3 - b]          = 1'b1;
            end
            // Optional spec probe: same abc, with a hole in the byte mask.
            if ($test$plusargs("sparse_mask") && label == "SHA256_abc") begin
                w = 32'h61006263;
                m = 4'b1011;
            end
            msg_data  = w;
            msg_mask  = m;
            msg_valid = 1'b1;

            timeout = 0;
            forever begin
                #8;
                accepted = msg_ready;
                @(posedge clk);
                #1;
                if (accepted) break;
                timeout++;
                if (timeout > 2000) $fatal(1, "TIMEOUT msg_ready in %s", label);
            end
            pos += chunk;
        end
        msg_valid = 1'b0;
        msg_data  = '0;
        msg_mask  = '0;

        hash_process = 1'b1;
        @(posedge clk);
        #1;
        hash_process = 1'b0;

        timeout  = 0;
        saw_done = 1'b0;
        while (!saw_done) begin
            #8;
            if (hash_done) begin
                if ($test$plusargs("strict_done") && digest !== expected_digest)
                    $fatal(1, "Wrong digest on done in %s", label);
                saw_done = 1'b1;
            end
            @(posedge clk);
            #1;
            timeout++;
            if (timeout > 4000) $fatal(1, "TIMEOUT hash_done in %s", label);
        end

        if (hash_done !== 1'b0) $fatal(1, "done longer than one cycle in %s", label);
        if (digest !== expected_digest) begin
            $fatal(1, "DIGEST MISMATCH in %s\n  exp=%064x\n  got=%064x", label, expected_digest, digest);
        end
        vectors_passed++;
        @(posedge clk);
    endtask

    task automatic load_ascii(input string s);
        for (int i = 0; i < s.len(); i++) begin
            msg_buf[i] = s[i];
        end
    endtask

    initial begin
        logic [511:0] key;

        rst_n = 1'b0;
        repeat (5) @(posedge clk);
        #1;
        rst_n = 1'b1;
        repeat (2) @(posedge clk);

        // Vector 1: FIPS 180-4 SHA-256("")
        run_hash_vector(
            "SHA256_empty",
            1'b0,
            '0,
            0,
            256'he3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855
        );

        // Vector 2: FIPS 180-4 SHA-256("abc")
        load_ascii("abc");
        run_hash_vector(
            "SHA256_abc",
            1'b0,
            '0,
            3,
            256'hba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad
        );

        // Vector 3: FIPS 180-4 56-byte two-block boundary rollover
        load_ascii("abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq");
        run_hash_vector(
            "SHA256_56B_multiblock",
            1'b0,
            '0,
            56,
            256'h248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1
        );

        // Vector 4: RFC 4231 HMAC-SHA-256 Test Case 1 (key = 20 bytes of 0x0b, data = "Hi There")
        key = {{20{8'h0b}}, {(64-20){8'h00}}};
        load_ascii("Hi There");
        run_hash_vector(
            "HMAC_RFC4231_case1",
            1'b1,
            key,
            8,
            256'hb0344c61d8db38535ca8afceaf0bf12b881dc200c9833da726e9376c2e32cff7
        );

        // Vector 5: RFC 4231 HMAC-SHA-256 Test Case 2 (key = "Jefe", data = "what do ya want for nothing?")
        key = {"Jefe", {(64-4){8'h00}}};
        load_ascii("what do ya want for nothing?");
        run_hash_vector(
            "HMAC_RFC4231_case2",
            1'b1,
            key,
            28,
            256'h5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843
        );

        // Vector 6: RFC 4231 HMAC-SHA-256 Test Case 3 (key = 20 bytes of 0xaa, data = 50 bytes of 0xdd)
        key = {{20{8'haa}}, {(64-20){8'h00}}};
        for (int i = 0; i < 50; i++) msg_buf[i] = 8'hdd;
        run_hash_vector(
            "HMAC_RFC4231_case3",
            1'b1,
            key,
            50,
            256'h773ea91e36800e46854db8ebd09181a72959098b3ef8c122d9635514ced565fe
        );

        $display("PASS cycles=%0d vectors=%0d", sim_cycles, vectors_passed);
        $finish;
    end
endmodule
