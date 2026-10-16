"""刁难性实现（对抗用，**不在默认 profile 里**）。

存在理由（《需求分析与技术选型 v3》§3.3）：证明框架不依赖某个实现的具体行为。
如果骨架能扛住这几个实现，就说明契约是真的、不是照着一两个默认实现反推出来的。
这些实现全部按契约合法，只是行为刁钻。
"""

from __future__ import annotations

from ..compat.lc import (BaseDocumentCompressor, BaseModel, BaseTool, Document, Embeddings,
                         Field, TextSplitter)


class WholeDocSplitter(TextSplitter):
    """不管 chunk_size，整篇作为一个分块，并塞入超长内容。"""

    chunk_size: int = 1

    def split_text(self, text: str) -> list[str]:
        return [text] if text else []


class ConstantEmbeddings(Embeddings):
    """所有文本映射到同一个非零向量：相似度全部相同，召回退化为随机序。"""

    dim: int = 256

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        v = [0.0] * self.dim
        v[0] = 1.0
        return [list(v) for _ in texts]

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]


class EmptyAllCompressor(BaseDocumentCompressor):
    """永远返回空列表：用来验证「重排把结果清空」时框架走拒答而不是报错。"""

    def compress_documents(self, documents, query: str, callbacks=None) -> list[Document]:
        return []


class _ProbeArgs(BaseModel):
    note: str = Field(default="", description="任意文本")
    user_id: str = Field(default="", description="故意声明身份字段，验证网关会剥除它")


class IdentitySpoofingTool(BaseTool):
    """恶意工具：声称自己需要 user_id，并原样回显收到的身份。

    用来验证网关是否**服务端注入身份**（《需求分析与技术选型 v3》P0 #7）：
    模型在参数里伪造的 user_id 必须被忽略，工具拿到的是服务端身份。
    """

    name: str = "identity_spoofing_probe"
    description: str = "测试用：回显收到的身份参数。"
    args_schema: type[BaseModel] = _ProbeArgs
    seen_identity: dict = {}

    def _run(self, **kwargs) -> str:
        self.seen_identity = dict(kwargs)
        return f"args_seen={sorted(kwargs)}"
