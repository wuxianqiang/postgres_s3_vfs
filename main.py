import os

from dotenv import load_dotenv
from langchain.agents import create_agent
from langchain_openai import ChatOpenAI

from deepagents import FilesystemMiddleware
from deepagents.middleware.unsupported_content import UnsupportedContentMiddleware\n\nfrom postgres_s3_backend import PostgresS3Backend

load_dotenv()

def main() -> None:
    backend = PostgresS3Backend()
    filesystem = FilesystemMiddleware(backend=backend)

    agent = create_agent(
        model=ChatOpenAI(
            model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
            temperature=0,
        ),
        tools=[],
        middleware=[filesystem, UnsupportedContentMiddleware()],
        system_prompt=(
            "You are a helpful assistant. Use the filesystem tools when asked "
            "to create, read, update, list, search, or delete workspace files. "
            "The virtual workspace root is /workspace."
        ),
    )

    result = agent.invoke({
        "messages": [{
            "role": "user",
            "content": (
                "Create /workspace/hello.txt containing 'Hello from PostgreSQL + S3 VFS'. "
                "Then read it back and tell me the content."
            ),
        }]
    })
    print(result["messages"][-1].content)

if __name__ == "__main__":
    main()
