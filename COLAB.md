# Free acquisition test, no GitHub, no card

Google Colab gives you a free Google-datacenter IP. Paste into a notebook cell:

    !pip -q install yt-dlp
    !yt-dlp -f "bv*[height<=1080]+ba/b[height<=1080]/b" --merge-output-format mp4 \
        -o "src.%(ext)s" "https://www.youtube.com/watch?v=dQw4w9WgXcQ"

Works  -> a datacenter IP can still pull YouTube today.
"Sign in to confirm you're not a bot" -> the block is real, and that is the number
that shapes ClipAble's architecture. Both outcomes are worth knowing.
