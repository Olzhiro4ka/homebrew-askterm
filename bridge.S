/* Private ABI for the pinned arm64 Q8_0 build, single session per process.
 * Public entry points preserve Darwin's frame pointer and vector ABI. */
    .include "constants.inc"
    .text
    .globl _askterm_open, _askterm_close, _askterm_step, _askterm_argmax
_askterm_open:
    b       model_init
_askterm_close:
    b       model_free
_askterm_argmax:
    b       argmax_f32

/* x0=token, x1=position, x2=want logits. Return borrowed float* in x0. */
_askterm_step:
    stp     x29, x30, [sp, #-16]!
    mov     x29, sp
    bl      transformer_forward
    adrp    x8, g_ctx@PAGE
    add     x8, x8, g_ctx@PAGEOFF
    ldr     x0, [x8, #CTX_BUF_LOGITS]
    ldp     x29, x30, [sp], #16
    ret
