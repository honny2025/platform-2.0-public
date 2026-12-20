"""Conservative checks for the current vLLM text benchmark pipeline."""

import re


def compatibility_reason(repo_id: str, task: str, tags: list[str] | None = None) -> str:
    if task != 'text-generation':
        return '当前跑分链路只支持文本生成模型；其它任务类型暂不能直接评测'
    lower_tags = {str(tag).lower() for tag in (tags or [])}
    lower_id = repo_id.lower()
    for format_name, label in (('gguf', 'GGUF'), ('mlx', 'MLX'), ('lora', 'LoRA')):
        if (re.search(rf'(^|[-_/]){format_name}([-_/]|$)', lower_id)
                or any(format_name in tag for tag in lower_tags)):
            return f'{label} 格式不适用于当前 vLLM 文本跑分链路'
    return ''
