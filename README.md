# PostgreSQL + S3 VFS for DeepAgents

基于 DeepAgents `BackendProtocol` 的自定义文件系统后端：

- PostgreSQL 保存文件元数据（tenant、虚拟路径、bucket、object key、大小、MIME、ETag、时间戳）。
- S3 兼容对象存储保存实际文件内容。
- 通过 `FilesystemMiddleware(backend=backend)` 接入 LangChain Agent。
- 支持文本文件的 `ls / read_file / write_file / edit_file / delete / glob / grep`。

> 当前示例面向 UTF-8 文本文件。二进制文件上传/下载接口尚未作为 Agent 工具开放。

## 1. 环境要求

- Python 3.11+
- PostgreSQL 13+
- 任意支持 S3 API / SigV4 的对象存储
- 可调用的 Chat Model（示例使用 OpenAI）

## 2. 安装

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\\Scripts\\activate
pip install -r requirements.txt
cp .env.example .env
```

编辑 `.env`，填入 PostgreSQL、S3 兼容服务和模型 API 配置。

`S3_ENDPOINT_URL` 必须是 S3 API Endpoint，而不是服务商的控制台 URL。Bucket 需要预先创建，并授予 Access Key 对象读、写、删权限。

## 3. 初始化数据库

```bash
python init_db.py
```

脚本会创建 `vfs_files` 表和索引。表中不保存文件正文。

## 4. 验证 PostgreSQL + S3 连接和 Backend

```bash
python smoke_test.py
```

该脚本会创建测试文件、读取、编辑、列目录、glob、grep，最后删除测试文件。

## 5. 启动 Agent

```bash
python main.py
```

Agent 会通过 `FilesystemMiddleware` 使用自定义 Backend。默认测试会创建并读取 `/workspace/hello.txt`。

## 6. 数据流

写入：

1. Backend 将文本编码为 UTF-8。
2. 先上传到 S3 的随机 object key。
3. 在 PostgreSQL 事务中锁定租户+路径，更新元数据指向新对象。
4. 数据库提交后尝试删除旧对象。

读取：

1. 按 tenant_id + path 查询 PostgreSQL 元数据。
2. 根据 bucket + object_key 从 S3 取回内容。
3. 返回 DeepAgents 的 `ReadResult`。

## 7. 多租户

`VFS_TENANT_ID` 是后端实例的租户标识。所有元数据读写都带 tenant_id，且唯一约束是 `(tenant_id, path)`。不同租户可以使用相同的虚拟路径。

不要让不可信用户自行控制 tenant_id；应由服务端身份认证层确定。

## 8. 重要限制

- 这是示例级 Backend，写入/编辑仅处理 UTF-8 文本。
- PostgreSQL 和 S3 之间没有分布式事务。上传成功而数据库失败时会尝试删除新对象；旧对象删除失败会留下孤儿对象，需要定期清理。
- 删除操作先删除数据库元数据，再删除 S3 对象；如果对象删除失败，会返回错误，但元数据已经删除。生产环境建议增加删除任务表/outbox 和后台重试任务。
- 当前 grep 会下载候选文本对象并在 Python 中搜索，适合小型文件集；大规模文件库应增加搜索索引或异步索引。
- 生产部署还应加入文件大小限制、权限策略、速率限制、审计日志、备份和对象生命周期策略。

## 9. 参考

- [DeepAgents BackendProtocol](https://reference.langchain.com/python/deepagents/backends/protocol/BackendProtocol)
- [FilesystemMiddleware](https://reference.langchain.com/python/deepagents/middleware/filesystem/FilesystemMiddleware)
