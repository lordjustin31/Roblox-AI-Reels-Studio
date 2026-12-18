from fastapi import FastAPI

app = FastAPI(
    title="Roblox AI Reels Studio",
    description="AI-powered Roblox storytelling video production platform",
    version="0.1.0"
)


@app.get("/")
def root():
    return {
        "message": "Roblox AI Reels Studio API is running!",
        "status": "online"
    }


@app.get("/api/health")
def health_check():
    return {
        "status": "healthy",
        "application": "Roblox AI Reels Studio"
    }