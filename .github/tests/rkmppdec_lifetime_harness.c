/* FFmpeg 3214b34b (LGPL-2.1-or-later): pinned public wrappers with mocked MPP boundaries. */
#include <assert.h>
#include <errno.h>
#include <inttypes.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define AVERROR(x) (-(x))
#define AVERROR_EXTERNAL (-10001)
#define AVERROR_EOF (-10002)
#define AVERROR_BUG (-10003)
#define AVERROR_INVALIDDATA (-10004)
#define AV_NOPTS_VALUE INT64_MIN
#define attribute_align_arg
#define av_cold
#define av_unused
#define av_assert0 assert
#define av_log(...) ((void)0)
#define AV_LOG_DEBUG 0
#define AV_LOG_ERROR 1
#define AV_FRAME_CROP_UNALIGNED 1
#define HAVE_THREADS 0
#define CONFIG_LIBLCEVC_DEC 0
#define AVMEDIA_TYPE_VIDEO 0
#define AVMEDIA_TYPE_AUDIO 1
#define AV_CODEC_CAP_DELAY 1
#define AV_CODEC_CAP_DR1 2
#define AV_CODEC_CAP_ENCODER_FLUSH 4
#define FF_CODEC_CAP_SETS_FRAME_PROPS 1
#define FF_CODEC_CB_TYPE_RECEIVE_FRAME 1
#define FF_THREAD_FRAME 1
#define AV_FRAME_FLAG_DISCARD 1
#define AV_FRAME_FLAG_KEY 2
#define AV_CODEC_FLAG_UNALIGNED 1
#define AV_EF_IGNORE_ERR 1
#define AV_EF_EXPLODE 2
#define AVDISCARD_NONKEY 1
#define AV_PKT_FLAG_KEY 1
#define FFMAX(a,b) ((a)>(b)?(a):(b))
#define FFALIGN(x,a) (((x)+(a)-1)&~((a)-1))
#define PTS_TO_MPP_PTS(x,tb) (x)
#define MPP_OK 0
#define MPP_NOK (-1)
#define MPP_ERR_TIMEOUT (-8)
#define MPP_ERR_BUFFER_FULL (-1012)
#define MPP_ERR_UNKNOW (-2)
#define MPP_TIMEOUT_NON_BLOCK 0
#define MPP_TIMEOUT_BLOCK (-1)
#define MPP_TIMEOUT_MAX 8000
#define MPP_SET_OUTPUT_TIMEOUT 1
#define MPP_DEC_SET_PARSER_FAST_MODE 2
#define MPP_DEC_SET_INFO_CHANGE_READY 3
#define MPP_FRAME_FMT_MASK 255
#define MPP_FRAME_FBC_MASK 256
#define MPP_FRAME_FLAG_FIELD_ORDER_MASK 3
#define MPP_FRAME_FLAG_DEINTERLACED 1
#define MPP_FRAME_FLAG_TOP_FIRST 2
#define KEY_INPUT_PACKET 1
#define KEY_OUTPUT_FRAME 2
#define RKMPP_DEC_PURE_EXTERNAL 1
#define AV_CODEC_ID_AV1 1
#define AV_CODEC_ID_MJPEG 2
#define AVCOL_PRI_UNSPECIFIED 0
#define AVCOL_TRC_UNSPECIFIED 0
#define AVCOL_SPC_UNSPECIFIED 0
#define AVCOL_RANGE_UNSPECIFIED 0
#define AVCHROMA_LOC_UNSPECIFIED 0
#define AVALPHA_MODE_UNSPECIFIED 0
#define AV_SAMPLE_FMT_NONE (-1)
enum AVPixelFormat { AV_PIX_FMT_NONE=-1, AV_PIX_FMT_DRM_PRIME=0, AV_PIX_FMT_NV12,
    AV_PIX_FMT_NV16, AV_PIX_FMT_NV24, AV_PIX_FMT_NV15, AV_PIX_FMT_NV20 };
enum AVPictureType { AV_PICTURE_TYPE_NONE=0, AV_PICTURE_TYPE_I };
typedef struct { int num, den; } AVRational;
typedef int AVClass;
typedef int MppFrameFormat;
typedef void *MppParam;
typedef struct Buffer { int refs; uint8_t bytes[64]; } *MppBuffer;
typedef struct Frame *MppFrame;
typedef struct Packet *MppPacket;
typedef struct Meta { MppFrame frame; MppPacket packet; } *MppMeta;
struct Frame { MppBuffer buffer; struct Meta meta; int eos, discard, errinfo, info_change, refs; int64_t pts; };
struct Packet { struct Meta meta; uint8_t *data; int size, eos; int64_t pts; MppBuffer buffer; };
typedef struct Group { int live; } *MppBufferGroup;
typedef struct AVBufferRef { int refs; uint8_t *data; MppFrame owned; } AVBufferRef;
typedef struct AVPacket { uint8_t *data; int size, flags, side_data_elems; int64_t pts, dts;
    AVBufferRef *buf; } AVPacket;
typedef struct AVFrame { AVBufferRef *buf[1], *hw_frames_ctx; uint8_t *data[1];
    int pict_type, flags, format, width, height;
    int color_primaries, color_trc, colorspace, color_range, chroma_location, alpha_mode;
    AVRational sample_aspect_ratio;
    struct { int nb_channels; } ch_layout;
    int sample_rate; int64_t pts, pkt_dts, best_effort_timestamp;
    size_t crop_top, crop_bottom, crop_left, crop_right;
    void *private_ref;
} AVFrame;
typedef struct BSF { AVPacket packet; int eos; } BSF;
typedef struct AVCodecInternal { int draining, draining_done, is_frame_mt;
    AVPacket *buffer_pkt, *in_pkt, *last_pkt_props; AVFrame *buffer_frame; BSF *bsf;
} AVCodecInternal;
typedef struct DecodeContext {
    AVCodecInternal avci;

    /**
     * This is set to AV_FRAME_FLAG_KEY for decoders of intra-only formats
     * (those whose codec descriptor has AV_CODEC_PROP_INTRA_ONLY set)
     * to set the flag generically.
     */
    int intra_only_flag;

    /**
     * This is set to AV_PICTURE_TYPE_I for intra only video decoders
     * and to AV_PICTURE_TYPE_NONE for other decoders. It is used to set
     * the AVFrame's pict_type before the decoder receives it.
     */
    enum AVPictureType initial_pict_type;

    /* to prevent infinite loop on errors when draining */
    int nb_draining_errors;

    /**
     * The caller has submitted a NULL packet on input.
     */
    int draining_started;

    int64_t pts_correction_num_faulty_pts; /// Number of incorrect PTS values so far
    int64_t pts_correction_num_faulty_dts; /// Number of incorrect DTS values so far
    int64_t pts_correction_last_pts;       /// PTS of the last frame
    int64_t pts_correction_last_dts;       /// DTS of the last frame

    /**
     * Bitmask indicating for which side data types we prefer user-supplied
     * (global or attached to packets) side data over bytestream.
     */
    uint64_t side_data_pref_mask;

#if CONFIG_LIBLCEVC_DEC
    struct {
        FFLCEVCContext *ctx;
        int frame;
        int base_width;
        int base_height;
        int width;
        int height;
    } lcevc;
#endif
} DecodeContext;
struct AVCodecContext;
typedef struct AVCodec { int type, capabilities; } AVCodec;
typedef struct AVCodecContext { void *priv_data; AVCodecInternal *internal;
    const AVCodec *codec; int codec_type, codec_id, width, height, coded_width, coded_height;
    int pix_fmt, sw_pix_fmt, skip_frame, err_recognition, active_thread_type, flags;
    int color_primaries, color_trc, colorspace, color_range, chroma_sample_location, alpha_mode;
    AVRational sample_aspect_ratio, pkt_timebase, framerate;
    int sample_fmt, sample_rate, apply_cropping; int64_t max_samples, frame_num;
    struct { int nb_channels; } ch_layout;
} AVCodecContext;
typedef struct FFCodec { AVCodec p; int caps_internal, cb_type;
    struct { int (*receive_frame)(AVCodecContext *, AVFrame *); } cb;
    void (*flush)(AVCodecContext *);
} FFCodec;
typedef struct FrameDecodeData {
    int (*hwaccel_priv_post_process)(AVCodecContext *, AVFrame *);
    int (*post_process)(AVCodecContext *, AVFrame *);
} FrameDecodeData;
#define ffcodec(c) ((const FFCodec *)(c))
#define AVPACKET_IS_EMPTY(p) (!(p)->data && !(p)->side_data_elems)
typedef struct MockCtx {
    struct { int ret; MppFrame frame; } out[4096]; int nout, cursor;
    int eos_full, eos_error, put_full, put_error, init_error, get_error, control_error, reset_error;
    int no_auto_eos, auto_frames, jpeg, timeout, eos_attempts, puts, gets, accepted_eos;
    int resets, destroys, finite_empty, blocks, control_calls;
    int64_t pts[4096]; int npts;
    int events[4096], nevents; /* reset=1, destroy=2, packet release=3, groups=4, refs=5 */
} *MppCtx;
typedef struct MppApi {
    int (*control)(MppCtx, int, MppParam);
    int (*decode_put_packet)(MppCtx, MppPacket);
    int (*decode_get_frame)(MppCtx, MppFrame *);
    int (*reset)(MppCtx);
} MppApi;
#define INSERT_STRUCTURES
static int packet_live, frame_live, buffer_live, ref_live;
static MppCtx active;
static void event(int n) { if (active) { assert(active->nevents<4096); active->events[active->nevents++]=n; } }
static AVBufferRef *ref_new(void) {
    AVBufferRef *r=calloc(1,sizeof(*r)); assert(r); r->refs=1; ref_live++; return r;
}
static void mpp_frame_deinit(MppFrame *p);
static void av_buffer_unref(AVBufferRef **p) {
    if (!*p) return;
    AVBufferRef *r=*p; *p=NULL;
    if (!--r->refs) { if (r->owned) mpp_frame_deinit(&r->owned); free(r->data); free(r); ref_live--; event(5); }
}
static void av_packet_unref(AVPacket *p) {
    if (p->buf) event(3);
    av_buffer_unref(&p->buf); memset(p,0,sizeof(*p)); p->pts=p->dts=AV_NOPTS_VALUE;
}
static int av_packet_ref(AVPacket *d,const AVPacket *s) {
    assert(!d->buf); *d=*s; if (d->buf) d->buf->refs++; return 0;
}
static void av_packet_move_ref(AVPacket *d,AVPacket *s) {
    assert(!d->buf); *d=*s; memset(s,0,sizeof(*s)); s->pts=s->dts=AV_NOPTS_VALUE;
}
static AVPacket input(int64_t pts) {
    AVPacket p={0}; p.buf=ref_new(); p.buf->data=malloc(8); assert(p.buf->data);
    memset(p.buf->data,42,8); p.data=p.buf->data; p.size=8; p.pts=pts; p.dts=pts; p.flags=AV_PKT_FLAG_KEY; return p;
}
static void av_frame_unref(AVFrame *f) {
    av_buffer_unref(&f->buf[0]); av_buffer_unref(&f->hw_frames_ctx);
    memset(f,0,sizeof(*f)); f->format=AV_PIX_FMT_NONE; f->pts=f->pkt_dts=AV_NOPTS_VALUE;
}
static void av_frame_move_ref(AVFrame *d,AVFrame *s) { *d=*s; memset(s,0,sizeof(*s)); s->format=AV_PIX_FMT_NONE; }
static AVFrame *av_frame_alloc(void) { AVFrame *f=calloc(1,sizeof(*f)); assert(f); f->format=AV_PIX_FMT_NONE; return f; }
static void av_frame_free(AVFrame **p) { if (*p) { av_frame_unref(*p); free(*p); *p=NULL; } }
static int avcodec_is_open(AVCodecContext *c) { return c->internal!=NULL; }
static int av_codec_is_decoder(const AVCodec *c) { return c!=NULL; }
static int ff_codec_is_decoder(const AVCodec *c) { return c!=NULL; }
static int av_codec_is_encoder(const AVCodec *c) { (void)c; return 0; }
static int av_bsf_send_packet(BSF *b,AVPacket *p) {
    if (b->packet.data) return AVERROR(EAGAIN);
    if (!p->data) b->eos=1; else av_packet_move_ref(&b->packet,p); return 0;
}
static int av_bsf_receive_packet(BSF *b,AVPacket *p) {
    if (b->packet.data) { av_packet_move_ref(p,&b->packet); return 0; }
    return b->eos?AVERROR_EOF:AVERROR(EAGAIN);
}
static void av_bsf_flush(BSF *b) { av_packet_unref(&b->packet); b->eos=0; }
static int extract_packet_props(AVCodecInternal *i,const AVPacket *p) { (void)i;(void)p;return 0; }
static int apply_param_change(AVCodecContext *c,const AVPacket *p) { (void)c;(void)p;return 0; }
static int ff_thread_get_packet(AVCodecContext *c,AVPacket *p) { (void)c;(void)p;assert(0);return AVERROR_BUG; }
static int ff_thread_receive_frame(AVCodecContext *c,AVFrame *f,unsigned n) { (void)c;(void)f;(void)n;assert(0);return AVERROR_BUG; }
static void ff_thread_flush(AVCodecContext *c) { (void)c;assert(0); }
static void ff_encode_flush_buffers(AVCodecContext *c) { (void)c;assert(0); }
static int ff_encode_receive_frame(AVCodecContext *c,AVFrame *f) { (void)c;(void)f;assert(0);return AVERROR_BUG; }
static int discard_samples(AVCodecContext *c,AVFrame *f,int64_t *n) { (void)c;(void)f;(void)n;assert(0);return AVERROR_BUG; }
static int decode_simple_receive_frame(AVCodecContext *c,AVFrame *f) { (void)c;(void)f;assert(0);return AVERROR_BUG; }
static int detect_colorspace(AVCodecContext *c,AVFrame *f) { (void)c;(void)f;return 0; }
static void emms_c(void) {}
static void av_refstruct_unref(void *p) { assert(!*(void **)p); }
#define av_channel_layout_copy(d,s) (0)
#define av_channel_layout_check(c) (1)
static int av_frame_apply_cropping(AVFrame *f,int n) { (void)f;(void)n;return 0; }
static int mpp_frame_init(MppFrame *p) { *p=calloc(1,sizeof(**p));assert(*p);(*p)->refs=1;frame_live++;return MPP_OK; }
static int mpp_buffer_get(MppBufferGroup g,MppBuffer *p,size_t n) {
    (void)g;(void)n; *p=calloc(1,sizeof(**p));assert(*p);(*p)->refs=1;buffer_live++;return MPP_OK;
}
static void mpp_buffer_put(MppBuffer b) { if (!--b->refs) {free(b);buffer_live--;} }
static void mpp_frame_set_buffer(MppFrame f,MppBuffer b) { f->buffer=b; b->refs++; }
static int mpp_packet_init(MppPacket *p,void *data,size_t n) {
    if (active->init_error) return active->init_error;
    *p=calloc(1,sizeof(**p));assert(*p);(*p)->data=data;(*p)->size=n;packet_live++;return MPP_OK;
}
static int mpp_packet_init_with_buffer(MppPacket *p,MppBuffer b) {
    int ret=mpp_packet_init(p,b->bytes,8); if (!ret) {(*p)->buffer=b;b->refs++;}return ret;
}
static void mpp_packet_deinit(MppPacket *p) {
    if (!*p) return; if ((*p)->buffer) mpp_buffer_put((*p)->buffer);free(*p);*p=NULL;packet_live--;
}
static void mpp_frame_deinit(MppFrame *p) {
    if (!*p) return; MppFrame f=*p; *p=NULL;
    if (!--f->refs) { if(f->meta.packet)mpp_packet_deinit(&f->meta.packet);if(f->buffer)mpp_buffer_put(f->buffer);free(f);frame_live--; }
}
static void mpp_packet_set_eos(MppPacket p) { p->eos=1; }
static void mpp_packet_set_pts(MppPacket p,int64_t pts) { p->pts=pts; }
static MppMeta mpp_packet_get_meta(MppPacket p) { return &p->meta; }
static int mpp_packet_has_meta(MppPacket p) { (void)p;return 1; }
static int mpp_meta_set_frame(MppMeta m,int key,MppFrame f) { (void)key;m->frame=f;return MPP_OK; }
static MppMeta mpp_frame_get_meta(MppFrame f) { return &f->meta; }
static int mpp_meta_get_packet(MppMeta m,int key,MppPacket *p) { (void)key;*p=m->packet;m->packet=NULL;return MPP_OK; }
static MppBuffer mpp_frame_get_buffer(MppFrame f) { return f->buffer; }
static int mpp_frame_get_eos(MppFrame f) { return f->eos; }
static int mpp_frame_get_discard(MppFrame f) { return f->discard; }
static int mpp_frame_get_errinfo(MppFrame f) { return f->errinfo; }
static int mpp_frame_get_info_change(MppFrame f) { return f->info_change; }
static int mpp_frame_get_mode(MppFrame f) { (void)f;return 0; }
static MppFrameFormat mpp_frame_get_fmt(MppFrame f) { (void)f;return 0; }
static int mpp_frame_get_width(MppFrame f) { (void)f;return 64; }
static int mpp_frame_get_height(MppFrame f) { (void)f;return 48; }
static int mpp_buffer_write(MppBuffer b,size_t o,const void *p,size_t n) { assert(o+n<=64);memcpy(b->bytes+o,p,n);return MPP_OK; }
static int mpp_buffer_sync_partial_end(MppBuffer b,size_t o,size_t n) { (void)b;(void)o;(void)n;return MPP_OK; }
static void mpp_buffer_group_put(MppBufferGroup g) { assert(g->live);g->live=0;event(4); }
static void queue(MppCtx c,MppFrame f,int ret) { assert(c->nout<4096); c->out[c->nout].frame=f;c->out[c->nout++].ret=ret; }
static MppFrame output(int64_t pts,int data,int eos,int discard,int err,int info) {
    MppFrame f; mpp_frame_init(&f); f->pts=pts;f->eos=eos;f->discard=discard;f->errinfo=err;f->info_change=info;
    if(data){MppBuffer b;mpp_buffer_get(NULL,&b,1);mpp_frame_set_buffer(f,b);mpp_buffer_put(b);}return f;
}
static int mock_control(MppCtx c,int cmd,MppParam p) {
    c->control_calls++; if(c->control_error)return c->control_error;
    if(cmd==MPP_SET_OUTPUT_TIMEOUT)c->timeout=*(int *)p;return MPP_OK;
}
static int mock_put(MppCtx c,MppPacket p) {
    c->puts++;
    if(p->eos) {
        c->eos_attempts++;
        if(c->eos_attempts>32){fprintf(stderr,"unbounded EOS put-only retry\n");abort();}
        if(c->eos_error)return c->eos_error;
        if(c->eos_full>0){c->eos_full--;return MPP_ERR_BUFFER_FULL;}
        if(c->eos_full<0)return MPP_ERR_BUFFER_FULL;
        c->accepted_eos++;
        if(!c->no_auto_eos)queue(c,output(0,0,1,0,0,0),MPP_OK);
    } else {
        if(c->put_error)return c->put_error;
        if(c->put_full>0){c->put_full--;return MPP_ERR_BUFFER_FULL;}
        if(c->put_full<0)return MPP_ERR_BUFFER_FULL;
        assert(p->data && p->data[0]==42); c->pts[c->npts++]=p->pts;
        if(c->jpeg) {
            MppFrame f=p->meta.frame;assert(f);f->pts=p->pts;f->meta.packet=p;queue(c,f,MPP_OK);
        } else if(c->auto_frames)queue(c,output(p->pts,1,0,0,0,0),MPP_OK);
    }
    return MPP_OK;
}
static int mock_get(MppCtx c,MppFrame *p) {
    c->gets++;*p=NULL;
    if(c->get_error)return c->get_error;
    if(c->cursor<c->nout){*p=c->out[c->cursor].frame;c->out[c->cursor].frame=NULL;return c->out[c->cursor++].ret;}
    if(c->timeout==MPP_TIMEOUT_BLOCK){c->blocks++;fprintf(stderr,"empty blocking drain after last EOS frame\n");abort();}
    if(c->timeout>0){c->finite_empty++;return MPP_ERR_TIMEOUT;}return MPP_OK;
}
static int mock_reset(MppCtx c) {
    event(1);c->resets++;if(c->reset_error)return c->reset_error;
    for(int i=c->cursor;i<c->nout;i++)mpp_frame_deinit(&c->out[i].frame);c->cursor=c->nout=0;return MPP_OK;
}
static void mpp_destroy(MppCtx c) {
    event(2);c->destroys++;for(int i=c->cursor;i<c->nout;i++)mpp_frame_deinit(&c->out[i].frame);c->cursor=c->nout=0;
}
static MppApi api={mock_control,mock_put,mock_get,mock_reset};
static int rkmpp_export_frame(AVCodecContext *c,AVFrame *f,MppFrame m) {
    assert(m->buffer);f->buf[0]=ref_new();f->buf[0]->owned=m;f->width=c->width;f->height=c->height;
    f->format=AV_PIX_FMT_DRM_PRIME;f->pts=m->pts;return 0;
}
static int ff_get_buffer(AVCodecContext *c,AVFrame *f,int n) {
    (void)n;f->buf[0]=ref_new();f->width=c->width;f->height=c->height;f->format=c->pix_fmt;return 0;
}
static int av_hwframe_transfer_data(AVFrame *d,AVFrame *s,int n) { (void)n;d->pts=s->pts;return 0; }
static int av_frame_copy_props(AVFrame *d,AVFrame *s) { d->pts=s->pts;return 0; }
static int rkmpp_get_av_format(int n) { (void)n;return AV_PIX_FMT_NV12; }
static int ff_get_format(AVCodecContext *c,const enum AVPixelFormat *f) { (void)c;return f[0]; }
static void rkmpp_export_avctx_color_props(AVCodecContext *c,MppFrame f) { (void)c;(void)f; }
static int av_opt_serialize(void *o,int a,int b,char **s,char x,char y) { (void)o;(void)a;(void)b;(void)s;(void)x;(void)y;return -1; }
static const char *av_get_pix_fmt_name(int f) { (void)f;return "mock"; }
static void av_freep(void *p) { void **q=p;free(*q);*q=NULL; }
static int rkmpp_set_buffer_group(AVCodecContext *c,enum AVPixelFormat f,int w,int h) { (void)f;(void)w;(void)h;RKMPPDecContext *r=c->priv_data;static struct Group g={1};r->buf_group=&g;return 0; }
int ff_decode_get_packet(AVCodecContext *,AVPacket *);
#define INSERT_FUNCTIONS
/* BEGIN PINNED WRAPPERS */
static DecodeContext *decode_ctx(AVCodecInternal *avci)
{
    return (DecodeContext *)avci;
}

static int decode_get_packet(AVCodecContext *avctx, AVPacket *pkt)
{
    AVCodecInternal *avci = avctx->internal;
    int ret;

    ret = av_bsf_receive_packet(avci->bsf, pkt);
    if (ret < 0)
        return ret;

    if (!(ffcodec(avctx->codec)->caps_internal & FF_CODEC_CAP_SETS_FRAME_PROPS)) {
        ret = extract_packet_props(avctx->internal, pkt);
        if (ret < 0)
            goto finish;
    }

    ret = apply_param_change(avctx, pkt);
    if (ret < 0)
        goto finish;

    return 0;
finish:
    av_packet_unref(pkt);
    return ret;
}

int ff_decode_get_packet(AVCodecContext *avctx, AVPacket *pkt)
{
    AVCodecInternal *avci = avctx->internal;
    DecodeContext     *dc = decode_ctx(avci);

    if (avci->draining)
        return AVERROR_EOF;

    /* If we are a worker thread, get the next packet from the threading
     * context. Otherwise we are the main (user-facing) context, so we get the
     * next packet from the input filterchain.
     */
    if (avctx->internal->is_frame_mt)
        return ff_thread_get_packet(avctx, pkt);

    while (1) {
        int ret = decode_get_packet(avctx, pkt);
        if (ret == AVERROR(EAGAIN) &&
            (!AVPACKET_IS_EMPTY(avci->buffer_pkt) || dc->draining_started)) {
            ret = av_bsf_send_packet(avci->bsf, avci->buffer_pkt);
            if (ret >= 0)
                continue;

            av_packet_unref(avci->buffer_pkt);
        }

        if (ret == AVERROR_EOF)
            avci->draining = 1;
        return ret;
    }
}

static int64_t guess_correct_pts(DecodeContext *dc,
                                 int64_t reordered_pts, int64_t dts)
{
    int64_t pts = AV_NOPTS_VALUE;

    if (dts != AV_NOPTS_VALUE) {
        dc->pts_correction_num_faulty_dts += dts <= dc->pts_correction_last_dts;
        dc->pts_correction_last_dts = dts;
    } else if (reordered_pts != AV_NOPTS_VALUE)
        dc->pts_correction_last_dts = reordered_pts;

    if (reordered_pts != AV_NOPTS_VALUE) {
        dc->pts_correction_num_faulty_pts += reordered_pts <= dc->pts_correction_last_pts;
        dc->pts_correction_last_pts = reordered_pts;
    } else if(dts != AV_NOPTS_VALUE)
        dc->pts_correction_last_pts = dts;

    if ((dc->pts_correction_num_faulty_pts<=dc->pts_correction_num_faulty_dts || dts == AV_NOPTS_VALUE)
       && reordered_pts != AV_NOPTS_VALUE)
        pts = reordered_pts;
    else
        pts = dts;

    return pts;
}

static int fill_frame_props(const AVCodecContext *avctx, AVFrame *frame)
{
    int ret;

    if (frame->color_primaries == AVCOL_PRI_UNSPECIFIED)
        frame->color_primaries = avctx->color_primaries;
    if (frame->color_trc == AVCOL_TRC_UNSPECIFIED)
        frame->color_trc = avctx->color_trc;
    if (frame->colorspace == AVCOL_SPC_UNSPECIFIED)
        frame->colorspace = avctx->colorspace;
    if (frame->color_range == AVCOL_RANGE_UNSPECIFIED)
        frame->color_range = avctx->color_range;
    if (frame->chroma_location == AVCHROMA_LOC_UNSPECIFIED)
        frame->chroma_location = avctx->chroma_sample_location;
    if (frame->alpha_mode == AVALPHA_MODE_UNSPECIFIED)
        frame->alpha_mode = avctx->alpha_mode;

    if (avctx->codec_type == AVMEDIA_TYPE_VIDEO) {
            if (!frame->sample_aspect_ratio.num)  frame->sample_aspect_ratio = avctx->sample_aspect_ratio;
            if (frame->format == AV_PIX_FMT_NONE) frame->format              = avctx->pix_fmt;
    } else if (avctx->codec->type == AVMEDIA_TYPE_AUDIO) {
        if (frame->format == AV_SAMPLE_FMT_NONE)
            frame->format = avctx->sample_fmt;
        if (!frame->ch_layout.nb_channels) {
            ret = av_channel_layout_copy(&frame->ch_layout, &avctx->ch_layout);
            if (ret < 0)
                return ret;
        }
        if (!frame->sample_rate)
            frame->sample_rate = avctx->sample_rate;
    }

    return 0;
}

int ff_decode_receive_frame_internal(AVCodecContext *avctx, AVFrame *frame)
{
    AVCodecInternal *avci = avctx->internal;
    DecodeContext     *dc = decode_ctx(avci);
    const FFCodec *const codec = ffcodec(avctx->codec);
    int ret;

    av_assert0(!frame->buf[0]);

    if (codec->cb_type == FF_CODEC_CB_TYPE_RECEIVE_FRAME) {
        while (1) {
            frame->pict_type = dc->initial_pict_type;
            frame->flags    |= dc->intra_only_flag;
            ret = codec->cb.receive_frame(avctx, frame);
            emms_c();
            if (!ret) {
                if (avctx->codec->type == AVMEDIA_TYPE_AUDIO) {
                    int64_t discarded_samples = 0;
                    ret = discard_samples(avctx, frame, &discarded_samples);
                }
                if (ret == AVERROR(EAGAIN) || (frame->flags & AV_FRAME_FLAG_DISCARD)) {
                    av_frame_unref(frame);
                    continue;
                }
            }
            break;
        }
    } else
        ret = decode_simple_receive_frame(avctx, frame);

    if (ret == AVERROR_EOF)
        avci->draining_done = 1;

    return ret;
}

static int decode_receive_frame_internal(AVCodecContext *avctx, AVFrame *frame,
                                         unsigned flags)
{
    AVCodecInternal *avci = avctx->internal;
    DecodeContext     *dc = decode_ctx(avci);
    int ret, ok;

    if (avctx->active_thread_type & FF_THREAD_FRAME)
        ret = ff_thread_receive_frame(avctx, frame, flags);
    else
        ret = ff_decode_receive_frame_internal(avctx, frame);

    /* preserve ret */
    ok = detect_colorspace(avctx, frame);
    if (ok < 0) {
        av_frame_unref(frame);
        return ok;
    }

    if (!ret) {
        if (avctx->codec_type == AVMEDIA_TYPE_VIDEO) {
            if (!frame->width)
                frame->width = avctx->width;
            if (!frame->height)
                frame->height = avctx->height;
        }

        ret = fill_frame_props(avctx, frame);
        if (ret < 0) {
            av_frame_unref(frame);
            return ret;
        }

        frame->best_effort_timestamp = guess_correct_pts(dc,
                                                         frame->pts,
                                                         frame->pkt_dts);

        /* the only case where decode data is not set should be decoders
         * that do not call ff_get_buffer() */
        av_assert0(frame->private_ref ||
                   !(avctx->codec->capabilities & AV_CODEC_CAP_DR1));

        if (frame->private_ref) {
            FrameDecodeData *fdd = frame->private_ref;

            if (fdd->hwaccel_priv_post_process) {
                ret = fdd->hwaccel_priv_post_process(avctx, frame);
                if (ret < 0) {
                    av_frame_unref(frame);
                    return ret;
                }
            }

            if (fdd->post_process) {
                ret = fdd->post_process(avctx, frame);
                if (ret < 0) {
                    av_frame_unref(frame);
                    return ret;
                }
            }
        }
    }

    /* free the per-frame decode data */
    av_refstruct_unref(&frame->private_ref);

    return ret;
}

int attribute_align_arg avcodec_send_packet(AVCodecContext *avctx, const AVPacket *avpkt)
{
    AVCodecInternal *avci = avctx->internal;
    DecodeContext     *dc = decode_ctx(avci);
    int ret;

    if (!avcodec_is_open(avctx) || !av_codec_is_decoder(avctx->codec))
        return AVERROR(EINVAL);

    if (dc->draining_started)
        return AVERROR_EOF;

    if (avpkt && !avpkt->size && avpkt->data)
        return AVERROR(EINVAL);

    if (avpkt && (avpkt->data || avpkt->side_data_elems)) {
        if (!AVPACKET_IS_EMPTY(avci->buffer_pkt))
            return AVERROR(EAGAIN);
        ret = av_packet_ref(avci->buffer_pkt, avpkt);
        if (ret < 0)
            return ret;
    } else
        dc->draining_started = 1;

    if (!avci->buffer_frame->buf[0] && !dc->draining_started) {
        ret = decode_receive_frame_internal(avctx, avci->buffer_frame, 0);
        if (ret < 0 && ret != AVERROR(EAGAIN) && ret != AVERROR_EOF)
            return ret;
    }

    return 0;
}

static int apply_cropping(AVCodecContext *avctx, AVFrame *frame)
{
    /* make sure we are noisy about decoders returning invalid cropping data */
    if (frame->crop_left >= INT_MAX - frame->crop_right        ||
        frame->crop_top  >= INT_MAX - frame->crop_bottom       ||
        (frame->crop_left + frame->crop_right) >= frame->width ||
        (frame->crop_top + frame->crop_bottom) >= frame->height) {
        av_log(avctx, AV_LOG_WARNING,
               "Invalid cropping information set by a decoder: "
               "%zu/%zu/%zu/%zu (frame size %dx%d). "
               "This is a bug, please report it\n",
               frame->crop_left, frame->crop_right, frame->crop_top, frame->crop_bottom,
               frame->width, frame->height);
        frame->crop_left   = 0;
        frame->crop_right  = 0;
        frame->crop_top    = 0;
        frame->crop_bottom = 0;
        return 0;
    }

    if (!avctx->apply_cropping)
        return 0;

    return av_frame_apply_cropping(frame, avctx->flags & AV_CODEC_FLAG_UNALIGNED ?
                                          AV_FRAME_CROP_UNALIGNED : 0);
}

static int frame_validate(AVCodecContext *avctx, AVFrame *frame)
{
    if (!frame->buf[0] || frame->format < 0)
        goto fail;

    switch (avctx->codec_type) {
    case AVMEDIA_TYPE_VIDEO:
        if (frame->width <= 0 || frame->height <= 0)
            goto fail;
        break;
    case AVMEDIA_TYPE_AUDIO:
        if (!av_channel_layout_check(&frame->ch_layout) ||
            frame->sample_rate <= 0)
            goto fail;

        break;
    default: av_assert0(0);
    }

    return 0;
fail:
    av_log(avctx, AV_LOG_ERROR, "An invalid frame was output by a decoder. "
           "This is a bug, please report it.\n");
    return AVERROR_BUG;
}

int ff_decode_receive_frame(AVCodecContext *avctx, AVFrame *frame, unsigned flags)
{
    AVCodecInternal *avci = avctx->internal;
    int ret;

    if (avci->buffer_frame->buf[0]) {
        av_frame_move_ref(frame, avci->buffer_frame);
    } else {
        ret = decode_receive_frame_internal(avctx, frame, flags);
        if (ret < 0)
            return ret;
    }

    ret = frame_validate(avctx, frame);
    if (ret < 0)
        goto fail;

    if (avctx->codec_type == AVMEDIA_TYPE_VIDEO) {
        ret = apply_cropping(avctx, frame);
        if (ret < 0)
            goto fail;
    }

    avctx->frame_num++;

    return 0;
fail:
    av_frame_unref(frame);
    return ret;
}

av_cold void ff_decode_flush_buffers(AVCodecContext *avctx)
{
    AVCodecInternal *avci = avctx->internal;
    DecodeContext     *dc = decode_ctx(avci);

    av_packet_unref(avci->last_pkt_props);
    av_packet_unref(avci->in_pkt);

    dc->pts_correction_last_pts =
    dc->pts_correction_last_dts = INT64_MIN;

    if (avci->bsf)
        av_bsf_flush(avci->bsf);

    dc->nb_draining_errors = 0;
    dc->draining_started   = 0;
}

int attribute_align_arg avcodec_receive_frame_flags(AVCodecContext *avctx,
                                               AVFrame *frame, unsigned flags)
{
    av_frame_unref(frame);

    if (!avcodec_is_open(avctx) || !avctx->codec)
        return AVERROR(EINVAL);

    if (ff_codec_is_decoder(avctx->codec))
        return ff_decode_receive_frame(avctx, frame, flags);
    return ff_encode_receive_frame(avctx, frame);
}

int avcodec_receive_frame(AVCodecContext *avctx, AVFrame *frame)
{
    return avcodec_receive_frame_flags(avctx, frame, 0);
}

void avcodec_flush_buffers(AVCodecContext *avctx)
{
    AVCodecInternal *avci = avctx->internal;

    if (av_codec_is_encoder(avctx->codec)) {
        int caps = avctx->codec->capabilities;

        if (!(caps & AV_CODEC_CAP_ENCODER_FLUSH)) {
            // Only encoders that explicitly declare support for it can be
            // flushed. Otherwise, this is a no-op.
            av_log(avctx, AV_LOG_WARNING, "Ignoring attempt to flush encoder "
                   "that doesn't support it\n");
            return;
        }
        ff_encode_flush_buffers(avctx);
    } else
        ff_decode_flush_buffers(avctx);

    avci->draining      = 0;
    avci->draining_done = 0;
    if (avci->buffer_frame)
        av_frame_unref(avci->buffer_frame);
    if (avci->buffer_pkt)
        av_packet_unref(avci->buffer_pkt);

    if (HAVE_THREADS && avctx->active_thread_type & FF_THREAD_FRAME &&
        !avci->is_frame_mt)
        ff_thread_flush(avctx);
    else if (ffcodec(avctx->codec)->flush)
        ffcodec(avctx->codec)->flush(avctx);
}
/* END PINNED WRAPPERS */

static FFCodec codec={.p={AVMEDIA_TYPE_VIDEO,AV_CODEC_CAP_DELAY},.caps_internal=FF_CODEC_CAP_SETS_FRAME_PROPS,
    .cb_type=FF_CODEC_CB_TYPE_RECEIVE_FRAME,.cb={rkmpp_decode_receive_frame},.flush=rkmpp_decode_flush};
typedef struct Fixture { AVCodecContext c; RKMPPDecContext r; struct MockCtx m; DecodeContext dc;
    AVPacket buffer,in,props; AVFrame buffered,f; BSF bsf; struct Group group,misc;
} Fixture;
static void setup(Fixture *x,int jpeg) {
    memset(x,0,sizeof(*x));active=&x->m;x->m.jpeg=jpeg;x->m.auto_frames=1;
    x->c=(AVCodecContext){.priv_data=&x->r,.internal=&x->dc.avci,.codec=&codec.p,.codec_type=AVMEDIA_TYPE_VIDEO,
        .codec_id=jpeg?AV_CODEC_ID_MJPEG:AV_CODEC_ID_AV1,.width=64,.height=48,.pix_fmt=AV_PIX_FMT_DRM_PRIME};
    x->r.mapi=&api;x->r.mctx=&x->m;x->r.last_pts=AV_NOPTS_VALUE;
    x->dc.avci.buffer_pkt=&x->buffer;x->dc.avci.in_pkt=&x->in;x->dc.avci.last_pkt_props=&x->props;
    x->dc.avci.buffer_frame=&x->buffered;x->dc.avci.bsf=&x->bsf;
    x->dc.pts_correction_last_pts=x->dc.pts_correction_last_dts=AV_NOPTS_VALUE;
    x->group.live=x->misc.live=1;x->r.buf_group=&x->group;x->r.buf_group_misc=&x->misc;
    x->r.buf_mode=RKMPP_DEC_PURE_EXTERNAL;x->r.hwframe=ref_new();x->r.hwdevice=ref_new();
}
static void finish(Fixture *x) {
    av_frame_unref(&x->f);av_frame_unref(&x->buffered);av_packet_unref(&x->buffer);
    av_packet_unref(&x->in);av_packet_unref(&x->props);av_bsf_flush(&x->bsf);
    rkmpp_decode_close(&x->c);rkmpp_decode_close(&x->c); /* partial/idempotent teardown */
    assert(!packet_live && !frame_live && !buffer_live && !ref_live);active=NULL;
}
static void send(Fixture *x,int64_t pts) {
    AVPacket p=input(pts);int ret=avcodec_send_packet(&x->c,&p);av_packet_unref(&p);assert(ret==0);
}
static void test_eos_data(void) {
    Fixture x;setup(&x,0);x.m.no_auto_eos=1;
    queue(&x.m,output(82,1,1,0,0,0),MPP_OK);
    assert(avcodec_send_packet(&x.c,NULL)==0);
    assert(avcodec_receive_frame(&x.c,&x.f)==0 && x.f.pts==82);
    int gets=x.m.gets;
    assert(avcodec_receive_frame(&x.c,&x.f)==AVERROR_EOF);
    assert(x.m.gets==gets && x.r.eof && x.dc.avci.draining_done && x.m.accepted_eos==1);
    finish(&x);
}
static void test_discard_drain(void) {
    Fixture x;setup(&x,0);
    queue(&x.m,output(1,1,0,1,0,0),MPP_OK);
    queue(&x.m,output(2,1,0,0,7,0),MPP_OK);
    queue(&x.m,output(3,0,0,0,0,1),MPP_OK);
    queue(&x.m,NULL,MPP_ERR_TIMEOUT);
    queue(&x.m,output(4,1,0,0,0,0),MPP_OK);
    assert(avcodec_send_packet(&x.c,NULL)==0);
    assert(avcodec_receive_frame(&x.c,&x.f)==0 && x.f.pts==4);
    assert(!x.dc.avci.draining_done && !x.r.eof);
    assert(avcodec_receive_frame(&x.c,&x.f)==AVERROR_EOF);
    finish(&x);
    /* A discarded EOS is still the real EOS, but never a returned frame. */
    setup(&x,0);x.m.no_auto_eos=1;queue(&x.m,output(1,1,1,1,0,0),MPP_OK);
    assert(avcodec_send_packet(&x.c,NULL)==0);
    assert(avcodec_receive_frame(&x.c,&x.f)==AVERROR_EOF);finish(&x);
}
static void test_eos_backpressure(void) {
    Fixture x;setup(&x,0);x.m.eos_full=2;
    queue(&x.m,output(1,1,0,0,0,0),MPP_OK);queue(&x.m,output(2,1,0,0,0,0),MPP_OK);
    assert(avcodec_send_packet(&x.c,NULL)==0);
    assert(avcodec_receive_frame(&x.c,&x.f)==0 && x.f.pts==1);
    assert(x.r.eos_pending && !x.r.draining && x.m.eos_attempts==1);
    assert(avcodec_receive_frame(&x.c,&x.f)==0 && x.f.pts==2);
    assert(x.r.eos_pending && x.m.eos_attempts==2);
    assert(avcodec_receive_frame(&x.c,&x.f)==AVERROR_EOF);
    assert(!x.r.eos_pending && x.m.accepted_eos==1 && x.m.eos_attempts==3);finish(&x);
    /* Congested EOS with a timeout then acceptance still drains in one public call. */
    setup(&x,0);x.m.eos_full=1;
    assert(avcodec_send_packet(&x.c,NULL)==0);
    assert(avcodec_receive_frame(&x.c,&x.f)==AVERROR_EOF);
    assert(x.m.finite_empty==1 && x.m.eos_attempts==2);finish(&x);
}
static void test_stalls_and_errors(void) {
    Fixture x;setup(&x,0);x.m.eos_full=-1;
    assert(avcodec_send_packet(&x.c,NULL)==0);
    assert(avcodec_receive_frame(&x.c,&x.f)==AVERROR_EXTERNAL);
    assert(x.m.eos_attempts==10 && x.m.finite_empty==10 && !x.r.eof && !x.dc.avci.draining_done);
    avcodec_flush_buffers(&x.c);assert(!x.r.eos_pending);finish(&x);
    for(int mode=0;mode<5;mode++) {
        setup(&x,0);
        if(mode==0)x.m.eos_error=-77;
        if(mode==1)x.m.init_error=-77;
        if(mode==2)x.m.get_error=-77;
        if(mode==3)x.m.control_error=-77;
        if(mode==4)x.m.no_auto_eos=1;
        assert(avcodec_send_packet(&x.c,NULL)==0);
        assert(avcodec_receive_frame(&x.c,&x.f)==AVERROR_EXTERNAL);
        assert(!x.r.eof && !x.dc.avci.draining_done);
        assert(x.m.eos_attempts<=1);
        if(mode==4)assert(x.m.finite_empty==10);
        finish(&x);
    }
    setup(&x,0);x.m.put_error=-77;AVPacket p=input(9);
    assert(avcodec_send_packet(&x.c,&p)==AVERROR_EXTERNAL);av_packet_unref(&p);
    assert(x.m.puts==1 && x.r.last_pkt.size==8 && x.r.last_pts==AV_NOPTS_VALUE);finish(&x);
    setup(&x,0);x.c.err_recognition=AV_EF_EXPLODE;queue(&x.m,output(1,1,0,0,7,0),MPP_OK);
    assert(avcodec_send_packet(&x.c,NULL)==0);
    assert(avcodec_receive_frame(&x.c,&x.f)==AVERROR_INVALIDDATA && !x.r.eof);
    assert(avcodec_receive_frame(&x.c,&x.f)==AVERROR_EOF);finish(&x);
}
static void pending(Fixture *x) {
    x->m.put_full=-1;queue(&x->m,output(1,1,0,0,0,0),MPP_OK);send(x,7);
    assert(x->r.last_pkt.size==8);av_frame_unref(&x->buffered);
}
static void test_pending_lifetime(void) {
    Fixture x;setup(&x,0);pending(&x);x.r.last_pts=999;
    avcodec_flush_buffers(&x.c);
    assert(!x.r.last_pkt.buf && x.r.last_pkt.size==0 && x.r.last_pts==AV_NOPTS_VALUE);
    assert(!x.r.draining && !x.r.eos_pending && !x.r.eof && !x.r.info_change && !x.r.got_frame);
    x.m.put_full=0;send(&x,AV_NOPTS_VALUE);assert(x.m.pts[0]==1);
    finish(&x);
    setup(&x,0);pending(&x);x.m.nevents=0;rkmpp_decode_close(&x.c);
    assert(!x.r.last_pkt.buf && x.r.last_pts==AV_NOPTS_VALUE);
    assert(x.m.events[0]==1 && x.m.events[1]==2 && x.m.events[2]==3);
    assert(x.m.destroys==1);finish(&x);
    setup(&x,0);pending(&x);x.m.reset_error=-77;
    avcodec_flush_buffers(&x.c);
    assert(!x.r.last_pkt.buf && x.r.last_pts==AV_NOPTS_VALUE && x.r.reset_failed);
    assert(avcodec_receive_frame(&x.c,&x.f)==AVERROR_EXTERNAL && !x.r.eof);
    x.m.reset_error=0;avcodec_flush_buffers(&x.c);assert(!x.r.reset_failed);finish(&x);
    /* NULL may be accepted while an older packet is pending: no public EAGAIN. */
    setup(&x,0);pending(&x);assert(avcodec_send_packet(&x.c,NULL)==0);
    assert(avcodec_receive_frame(&x.c,&x.f)==AVERROR_EXTERNAL);
    assert(x.m.finite_empty==10 && !x.dc.avci.draining_done);finish(&x);
}
static void test_mjpeg_and_loops(void) {
    Fixture x;setup(&x,1);send(&x,1);send(&x,2);
    assert(x.r.frames_pending==0 && x.buffer.size==8); /* second input still in public buffer_pkt */
    assert(avcodec_send_packet(&x.c,NULL)==0);
    assert(avcodec_receive_frame(&x.c,&x.f)==0 && x.f.pts==1);
    assert(avcodec_receive_frame(&x.c,&x.f)==0 && x.f.pts==2);
    assert(avcodec_receive_frame(&x.c,&x.f)==AVERROR_EOF && !x.m.accepted_eos);finish(&x);
    /* Asynchronous MJPEG: an empty nonblocking poll is not completion. */
    setup(&x,1);queue(&x.m,NULL,MPP_OK);queue(&x.m,NULL,MPP_ERR_TIMEOUT);send(&x,3);
    assert(x.r.frames_pending==1 && !x.buffered.buf[0]);
    assert(avcodec_send_packet(&x.c,NULL)==0);
    assert(avcodec_receive_frame(&x.c,&x.f)==0 && x.f.pts==3);
    assert(avcodec_receive_frame(&x.c,&x.f)==AVERROR_EOF);finish(&x);
    setup(&x,1);queue(&x.m,NULL,MPP_OK);send(&x,4);x.m.get_error=-77;
    assert(avcodec_send_packet(&x.c,NULL)==0);
    int gets=x.m.gets;
    assert(avcodec_receive_frame(&x.c,&x.f)==AVERROR_EXTERNAL);
    assert(x.m.gets==gets+1 && !x.r.eof);finish(&x);
    for(int pix=0;pix<2;pix++) {
        setup(&x,0);x.c.pix_fmt=pix?AV_PIX_FMT_NV15:AV_PIX_FMT_DRM_PRIME;
        for(int loop=0;loop<40;loop++) {
            for(int j=0;j<1+(loop%7);j++) {
                send(&x,AV_NOPTS_VALUE);assert(avcodec_receive_frame(&x.c,&x.f)==0);
                assert(x.f.pts==j+1);
            }
            if(loop%3) {
                assert(avcodec_send_packet(&x.c,NULL)==0);
                assert(avcodec_receive_frame(&x.c,&x.f)==AVERROR_EOF);
            }
            avcodec_flush_buffers(&x.c);
            assert(x.r.last_pts==AV_NOPTS_VALUE && !x.r.eof && !x.r.eos_pending);
        }
        finish(&x);
    }
}
static void test_public_backpressure(void) {
    Fixture x;setup(&x,0);x.m.put_full=-1;
    queue(&x.m,output(1,1,0,0,0,0),MPP_OK);send(&x,7);
    assert(x.r.last_pkt.size==8 && x.buffered.buf[0]);
    send(&x,8); /* buffered input is accepted, but pending packet cannot progress */
    AVPacket p=input(9);assert(avcodec_send_packet(&x.c,&p)==AVERROR(EAGAIN));av_packet_unref(&p);
    assert(avcodec_receive_frame(&x.c,&x.f)==0); /* buffered prior output */
    assert(avcodec_receive_frame(&x.c,&x.f)==AVERROR_EXTERNAL); /* never double EAGAIN */
    finish(&x);
}
static void test_close_leak(void) {
    Fixture x;setup(&x,0);pending(&x);
    av_bsf_flush(&x.bsf);rkmpp_decode_close(&x.c);
    /* No source/counter assertion: LeakSanitizer must catch removed close unref. */
    active=NULL;
}
int main(int argc,char **argv) {
    if(argc==2) {
        if(!strcmp(argv[1],"eos-data"))test_eos_data();
        else if(!strcmp(argv[1],"discard"))test_discard_drain();
        else if(!strcmp(argv[1],"eos-full"))test_stalls_and_errors();
        else if(!strcmp(argv[1],"pending"))test_pending_lifetime();
        else if(!strcmp(argv[1],"loops"))test_mjpeg_and_loops();
        else if(!strcmp(argv[1],"close-leak"))test_close_leak();
        else abort();
    } else {
        test_eos_data();test_discard_drain();test_eos_backpressure();test_stalls_and_errors();
        test_pending_lifetime();test_mjpeg_and_loops();test_public_backpressure();
    }
    puts("RKMPP decoder actual-function public-wrapper regressions passed");return 0;
}
