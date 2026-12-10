import argparse
import os
import uvicorn


def main():
    parser = argparse.ArgumentParser(description="Lumo · Мира")
    parser.add_argument("--demo",action="store_true",help="Run without a local model")
    parser.add_argument("--port",type=int,default=8000)
    args = parser.parse_args()
    if args.demo:
        os.environ["COMPANION_MODE"] = "demo"
    uvicorn.run("companion.app:create_app",factory=True,host="127.0.0.1",port=args.port)


if __name__ == "__main__":
    main()
