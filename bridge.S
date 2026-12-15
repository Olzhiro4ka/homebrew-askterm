/* Private ABI for the pinned arm64 Q8_0 build, single session per process.
 * Public entry points preserve Darwin's frame pointer and vector ABI. */
    .include "constants.inc"
    .text
    .globl _asmsh_open, _asmsh_close, _asmsh_step, _asmsh_argmax
_asmsh_open:
    b       model_init
_asmsh_close:
    b       model_free
_asmsh_argmax:
    b       argmax_f32

/* x0=token, x1=position, x2=want logits. Return borrowed float* in x0. */
_asmsh_step:
    stp     x29, x30, [sp, #-16]!
    mov     x29, sp
    bl      transformer_forward
    adrp    x8, g_ctx@PAGE
    add     x8, x8, g_ctx@PAGEOFF
    ldr     x0, [x8, #CTX_BUF_LOGITS]
    ldp     x29, x30, [sp], #16
    ret
