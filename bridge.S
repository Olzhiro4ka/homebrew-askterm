/* Private ABI for the pinned arm64 builds, single session per process.
 * Public entry points preserve Darwin's frame pointer and vector ABI. */
    .include "constants.inc"
    .text
    .globl _askterm_open, _askterm_close, _askterm_step, _askterm_argmax
    .ifndef Q4
    .globl _askterm_threads
_askterm_threads:
    b       start_workers
    .endif
_askterm_open:
    b       model_init
_askterm_close:
    b       model_free
_askterm_argmax:
    b       argmax_f32

/* Encode one non-empty, NUL-free UTF-8 message against the open model.
 * x0=bytes, x1=buffer of MAX_PROMPT_TOKENS uint32_t. Return count or zero. */
    .globl _askterm_encode
_askterm_encode:
    mov     x2, x1
    mov     x1, x0
    adrp    x0, g_ctx@PAGE
    add     x0, x0, g_ctx@PAGEOFF
    mov     w3, #1
    b       text_prompt

/* x0=token, x1=position, x2=want logits. Return borrowed float* in x0. */
_askterm_step:
    stp     x29, x30, [sp, #-16]!
    mov     x29, sp
    .ifdef PREFILL
    /* The scalar entry point still handles decode and end-of-turn tokens. */
    sub     sp, sp, #16
    str     w0, [sp]
    mov     x0, sp
    mov     x3, #1
    bl      transformer_forward
    add     sp, sp, #16
    b       Llogits

    /* x0=uint32_t*, x1=position, x2=want logits, x3=width (1..4). */
    .globl _askterm_batch
_askterm_batch:
    stp     x29, x30, [sp, #-16]!
    mov     x29, sp
    .endif
    bl      transformer_forward
Llogits:
    adrp    x8, g_ctx@PAGE
    add     x8, x8, g_ctx@PAGEOFF
    ldr     x0, [x8, #CTX_BUF_LOGITS]
    ldp     x29, x30, [sp], #16
    ret
