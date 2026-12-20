# Malayalam Morning Headlines

Builds a Malayalam audio news bulletin daily at about 7:15 AM Chicago time and publishes it as a podcast feed.

## Setup (10 minutes)
1. Create a public GitHub repo named `malayalam-news`, upload all files in this folder (keep the .github folder).
2. Settings > Pages > Deploy from branch > `main` > folder `/docs`.
3. Settings > Actions > General > Workflow permissions > Read and write.
4. Optional: add secret `GEMINI_API_KEY` (free at aistudio.google.com) for anchor-style summaries. Without it, the bulletin reads feed headlines plus the first summary sentence.
5. Actions tab > Daily Malayalam Bulletin > Run workflow (first test).
6. iPhone: Podcasts app > Library > ... > Follow a Show by URL > `https://YOUR_USERNAME.github.io/malayalam-news/feed.xml`
   Turn on automatic downloads for the show.

Edit `feeds.txt` to change sources. Change the voice with the VOICE env var (ml-IN-SobhanaNeural for female).
