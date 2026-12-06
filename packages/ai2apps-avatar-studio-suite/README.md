# Avatar Studio Suite

本套件提供两个独立 Mini-App：

- **照片说话**（`ai2apps.avatar.photo-speaking`）：仅在 Video Studio 中，用照片与音频通过视频模型生成说话视频，保留原任务与 AaAT。
- **高斯3D数字人**（`ai2apps.avatar.gaussian3d`）：在 Imagine Studio 与 Video Studio 均可打开。包含 LAM 数字人列表、照片重建/导入、详情预览与改名、表情/眨眼/视线及默认恢复、资产视频生成和实时输出。

两个高斯3D入口复用原有 actor/installation 资产库，无需复制或重建已有数字人。任务、推理调用、配置及共享输出归属当前 Studio 和实例；不能通过另一 Studio 的 mount 访问其任务。新 Mini-App 独立保存草稿和观察任务，不加载照片说话模型或冒充其 AaAT。模型仅在用户明确配置时处理；打开列表不下载模型。

## 依赖与选择

照片说话声明 `video.avatar_generation`；高斯3D数字人仅要求 `avatar.workspace`，重建/实时/口型/手势模型为可选操作依赖。Host ACPF 根据用户选择安装对应模型 Package、兼容 Runtime 和 checkpoint；不会同时强制安装所有模型。

- 默认：FlashHead Lite，最长 60 秒。
- 可选：FlashHead Pro，最长 10 秒；EchoMimic V3。
- Mini-App 根据已安装模型的签名能力读取预设、分辨率和时长限制，不包含模型名称判断。
- `ai2apps.json.dependencies` 为空是有意的：可替换模型通过能力配置解析，模型 Package 自己声明 Runtime 依赖。App Package 不打包模型、Runtime 或权重。

## 工作流

模型菜单中的“安装模型…”启动 ACPF。图片与声音使用素材槽位，可从 Finder、Gallery、图片/声音 Output 拖入，也可点击选择；支持预览、替换和移除。选择模型及其支持的模式后，提交到 Host 持久视频队列。切换或关闭 Mini-App 不会取消已接收的任务；重新打开可恢复状态，支持显式取消和使用冻结输入重试。Local 进程重启中断的推理由队列标记，用户可重试；不承诺从模型中间状态续算。

视频交给 Video Studio 的 Host Runs/Artifacts 与 Preview & Output，Mini-App 不维护独立播放器、下载或输出历史。

## 历史 0.1.0 验收记录

0.1.0 源码开发候选，使用固定 App-Dev 源码挂载。已验证 ACPF 真实安装、冻结输入重试、切换 Mini-App 后后台生成和 Host 成片预览：Lite 两秒输入生成 512×512 / 25 fps / 50 帧视频及音轨。FlashHead 模型 0.1.0 已发布；本 Mini-App 尚未发布。当前依赖本轮新增的 Host 持久任务桥接，正式发布必须先纳入 Desktop Release 并完成签名归档的严格沙箱安装验收。

完整通用数字人接口的 plan、人物准备和实时会话仍为后续设计；当前实现范围是单人照片加音轨的离线生成。


## Interface languages

The Mini-App follows the studio locale: English, Simplified Chinese, Traditional Chinese, Japanese, Korean, French, Spanish, Brazilian Portuguese and Russian. `web/locales.js` contains the catalogs; `web/i18n.js` handles regional aliases and English fallback. The Host supplies the locale through the mount URL and Studio handshake; language changes preserve selected input files and model settings. Unknown model preset names and upstream diagnostic messages remain as provided. Source changes require a newly built and published Package before installed copies update.


## Audio input

The audio slot shows the selected file name, size, duration and a native audio player. Record audio uses the Video Studio Host microphone bridge; stopping uses the recording, discarding keeps the previous input. Recording stops at the model duration limit (with a small encoding margin), and the Host releases the microphone when the mount closes. Browser microphone permission is requested only after clicking Record. Unsupported preview codecs show an explicit message. Host recording support and blob-media CSP must be deployed with this Package update.


## AaAT ownership (0.1.5)

This release owns its executable AaAT declarations and parameter schemas in signed `app.yaml.mini_apps[].aaat`. It requires the versioned native Host SDK protocol declared by each export (`ai2apps.mini-app-host-exports/v1`). The matching Desktop host registers exports only while this exact Package is installed, enabled, and compatible. The capability catalog alone never enables execution. Older Desktop hosts must be upgraded for this ownership contract. Existing native queues, original material references, and shared Studio Output are reused.

## Lip-sync post-processing (0.1.6)

Talking Portrait can pass its generated video and driving audio to an installed lip-sync model. Enable lip-sync post-processing and choose a model compatible with the avatar frame rate. Wav2Lip GAN supports 24 and 25 fps, and LatentSync 1.6 supports 25 fps. Install the desired checkpoint separately in Discover. Models with mandatory built-in refinement keep their own processor.


## Avatar workspace candidate 0.2.0

The existing Talking Portrait entry now contains Create avatar / Generate video /
Live output tabs. Asset files and live lifecycle belong to the Host; saved videos
remain in Video Studio shared Output. The new optional capabilities do not block
legacy photo+audio models. Configuration never starts reconstruction, generation
or live output automatically.

Saved Gaussian video mode renders the selected asset and uses the installed
source-video lip-sync provider (Wav2Lip or LatentSync); it does not rerun photo
reconstruction. Live v1 currently supports idle head movement over green/white/
black backgrounds and a revocable loopback OBS browser-source address. Audio and
camera live driving, transparent video output, virtual
camera and direct platform broadcasting are pending and are not advertised.

The asset/rendering paths require the new LAM Model Package and Runtime CPU-stage
profile. This source candidate is not a published upgrade; do not treat source
unit tests as signed installation or full App acceptance.


Body composition implementation (unpublished): new assets include a segmented
static body and feathered neck placement. Asset video offers full original canvas
or head-only framing, durable audio preview, rendering progress, cancellation and
explicit retry; one Host Run hands off to the original lip-sync queue/shared
Output. Original body/hands remain still. Tested 45-second Wav2Lip and LatentSync
clips and SDK cancellation/Worker restart reuse. Publication and installed-App
acceptance remain deferred until user review.


## Native meeting output and optional body gestures (0.2.5 candidate)

The updated Desktop owns virtual Camera/Microphone setup and synchronized output; this App Package never installs drivers. Ordinary browsers or older Desktop builds show an explicit Desktop requirement. First setup uses the existing signed containing App, Apple system-extension approval and administrator audio-driver installation; system defaults are preserved. Real-time integrated output currently supports the fast phonetic driver or silent idle video, not segmented Wav2Lip output.

Gesture materials are optional per-avatar assets. Select a first/last-frame capable model from the shared Video Studio catalog. Missing local models use existing ACPF with the exact selected model, or the device recommendation when none is selected. Configure-only completion never submits a video. Existing Node/BYOK models keep their original execution/credential/billing paths. Generated clips use the same source portrait at both ends, request fixed head/torso/shoulders and hands below the face, and appear in shared Output. Review the clip, prepare its person/motion layers, then explicitly save it for playback. Prompts cannot guarantee motion or hand quality.

Accepted gestures play once alongside LAM phonetic speech. The Host binds the live crop to the saved body's static pixels, uses generated body motion only below the neck, and retains live face/audio. Alignment failure stops the gesture while leaving speech live. A gesture cannot interrupt another gesture; generation/preparation requires stopping live output. Current installation and device acceptance status remains in the Desktop release ledger; this source candidate is not a public release.
