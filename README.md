# Praat API

这是给口语作业批改智能体使用的在线 Praat 声学分析服务。

它接收学生媒体文件 URL，自动用 `ffmpeg` 转为 16kHz WAV，再用 `praat-parselmouth` 提取：

- 时长
- 语速估计
- 音高均值、范围
- 长停顿
- 可供反馈模型使用的问题提示

## 本地运行

```bash
cd /Users/lxy/Documents/口语作业批改/speech-grading-prototype/praat-api
python3 -m pip install -r requirements.txt
uvicorn server:app --host 0.0.0.0 --port 8000
```

测试：

```bash
curl http://localhost:8000/health
```

## 在线部署

推荐部署到 Render / Railway / Fly.io 这类支持 Docker 的平台。

部署后会得到一个 HTTPS 地址，例如：

```txt
https://your-praat-api.onrender.com
```

然后在 Supabase Edge Function secrets 里设置：

```bash
supabase secrets set PRAAT_API_URL=https://your-praat-api.onrender.com
```

这样学生提交后，`analyze-speaking` 函数会自动调用 Praat API，不需要教师手动粘贴 JSON。
