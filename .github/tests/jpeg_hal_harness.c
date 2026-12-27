/* Execute the patched mpp_enc_hal_init; registry and device APIs are mocked. */
#include <assert.h>
#include <stdint.h>
#include <stdlib.h>

#define VPU_CLIENT_RKVENC 16
#define VPU_CLIENT_VEPU1 17
#define VPU_CLIENT_VEPU2 18
#define VPU_CLIENT_VEPU2_JPEG 19
#define VPU_CLIENT_JPEG_ENC 20
#define VPU_CLIENT_VEPU22 24
#define HAVE_VEPU2 (1u << VPU_CLIENT_VEPU2)
#define HAVE_VEPU2_JPEG (1u << VPU_CLIENT_VEPU2_JPEG)
#define MPP_VIDEO_CodingMJPEG 8
#define MPP_OK 0
#define MPP_NOK -1
#define MPP_ERR_NULL_PTR -2
#define MPP_ERR_MALLOC -3
#define enc_hal_dbg_flow(...) ((void)0)
#define mpp_err_f(...) ((void)0)
#define mpp_calloc(t, n) ((t *)calloc(n, sizeof(t)))
#define MPP_FREE(p) do { free(p); (p) = NULL; } while (0)
typedef int MPP_RET;
typedef int MppCodingType;
typedef uint32_t RK_U32;
typedef void *MppEncHal;
typedef struct { int client, coding; } MppEncHalApi;
typedef struct { int coding, type; } MppEncHalCfg;
typedef struct { const MppEncHalApi *api; } MppEncHalImpl;
static uint32_t bits, registered, allowed_codecs;
static int actual_client, selected, api_calls, init_failure;
static MppEncHalApi apis[32];
static uint32_t mpp_get_vcodec_type(void) { return bits; }
static const MppEncHalApi *mpp_enc_hal_api_get(int coding, int client)
{
    api_calls++;
    /* Exact identity match, as in the pinned registry. No identity19 API. */
    if (!(registered & (1u << client)) || !(allowed_codecs & (1u << coding)) || client == 19)
        return NULL;
    apis[client].coding = coding;
    apis[client].client = client;
    return &apis[client];
}
static int hal_impl_init(MppEncHalImpl *p, const MppEncHalApi *api, MppEncHalCfg *cfg)
{
    p->api = api;
    selected = api->client;
    /* Pinned hal_jpege_vepu2_init's real capability choice, not registry ID. */
    cfg->type = (api->coding == MPP_VIDEO_CodingMJPEG && api->client == 18 &&
                 (bits & HAVE_VEPU2_JPEG)) ? 19 : api->client;
    actual_client = cfg->type;
    assert(bits & (1u << actual_client));
    return init_failure;
}
#define TRY_GET_ENC_HAL_API(client_type) \
    if (vcodec_type & (1u << (client_type))) { \
        api = mpp_enc_hal_api_get(coding, (client_type)); \
        if (api) { ret = hal_impl_init(p, api, cfg); break; } \
    }

/* PATCHED_HAL_INIT */

static int expected(int coding)
{
    const int order[] = {16, 20, 18, 17, 24};
    if (!(allowed_codecs & (1u << coding)))
        return -1;
    for (unsigned i = 0; i < sizeof(order) / sizeof(order[0]); i++) {
        int id = order[i];
        if (coding != MPP_VIDEO_CodingMJPEG && id == 20)
            continue;
        uint32_t present = bits & (1u << id);
        if (coding == MPP_VIDEO_CodingMJPEG && id == 18)
            present = bits & (HAVE_VEPU2 | HAVE_VEPU2_JPEG);
        if (present && (registered & (1u << id)))
            return id;
    }
    return -1;
}
int main(void)
{
    const int clients[] = {16,17,18,19,20,24,9};
    for (unsigned b = 0; b < 128; b++) {
        /* Unrelated decoder/deinterlacer bits must never become encode bits. */
        bits = (1u << 4) | (1u << 28) | (1u << 31);
        for (unsigned i = 0; i < 7; i++)
            if (b & (1u << i)) bits |= 1u << clients[i];
        for (unsigned r = 0; r < 128; r++) {
            registered = 0;
            for (unsigned i = 0; i < 7; i++)
                if (r & (1u << i)) registered |= 1u << clients[i];
            for (unsigned c = 0; c < 32; c++) {
                for (int available = 0; available < 2; available++) {
                    int coding = c;
                    allowed_codecs = available ? (1u << coding) : 0;
                    int want = expected(coding);
                    selected = actual_client = -1;
                    init_failure = 0;
                    uint32_t real_bits = bits;
                    MppEncHal ctx = (void *)(uintptr_t)1;
                    MppEncHalCfg cfg = {.coding = coding};
                    int ret = mpp_enc_hal_init(&ctx, &cfg);
                    assert(bits == real_bits);
                    assert(selected == want);
                    assert((ret == 0) == (want >= 0));
                    if (want >= 0) {
                        assert(ctx);
                        int device = coding == 8 && want == 18 && (bits & HAVE_VEPU2_JPEG) ? 19 : want;
                        assert(actual_client == device);
                        free(ctx);
                    } else assert(!ctx);
                }
            }
        }
    }
    bits = HAVE_VEPU2_JPEG;
    registered = HAVE_VEPU2;
    allowed_codecs = 1u << 8;
    init_failure = -99;
    api_calls = 0;
    MppEncHal ctx;
    MppEncHalCfg cfg = {.coding = 8};
    assert(mpp_enc_hal_init(&ctx, &cfg) == -99 && !ctx && api_calls == 1);
    assert(mpp_enc_hal_init(NULL, &cfg) == MPP_ERR_NULL_PTR);
    assert(mpp_enc_hal_init(&ctx, NULL) == MPP_ERR_NULL_PTR);
    return 0;
}
