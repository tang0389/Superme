export type ResourceKind = 'MCP' | 'Skills' | 'API' | 'Tools'

export interface Resource {
  id: string
  name: string
  kind: ResourceKind
  enabled: boolean
  summary: string
  detail: string
  icon: 'folder' | 'globe' | 'pen' | 'book' | 'sparkles' | 'layers' | 'code' | 'search'
}

export interface LibraryItem {
  id: string
  title: string
  collection: string
  kind: string
  body: string
}

export interface MemoryItem {
  id: string
  title: string
  body: string
  scope: string
  pinned: boolean
}

export const resourceKinds: ResourceKind[] = ['MCP', 'Skills', 'API', 'Tools']

export function initialResources(): Resource[] {
  return [
    { id: 'mcp-files', name: 'Filesystem', kind: 'MCP', enabled: true, icon: 'folder', summary: '文件与目录', detail: '文件工具的示例配置。此预览不会读取目录、启动 MCP 服务或发布工具。' },
    { id: 'mcp-web', name: 'Web Search', kind: 'MCP', enabled: false, icon: 'globe', summary: '网页搜索', detail: '网页搜索能力的示例配置。开关只记录本次预览中的选择，不会发送网络搜索请求。' },
    { id: 'skill-writing', name: 'Writing Assistant', kind: 'Skills', enabled: true, icon: 'pen', summary: '写作与校对', detail: '写作技能的示例条目。此处不会向任何客户端安装、发布或加载技能。' },
    { id: 'skill-research', name: 'Research Notes', kind: 'Skills', enabled: true, icon: 'book', summary: '研究笔记', detail: '研究整理技能的示例条目。启用选择只保留在内存中，刷新后恢复。' },
    { id: 'api-generate', name: 'Model Gateway', kind: 'API', enabled: true, icon: 'sparkles', summary: '文本生成', detail: '模型生成路由的示例配置。未配置供应商凭据，不会调用真实模型或消耗额度。' },
    { id: 'api-embedding', name: 'Embedding', kind: 'API', enabled: false, icon: 'layers', summary: '语义向量', detail: '向量能力的示例配置。此预览不会生成向量、建立索引或访问模型服务。' },
    { id: 'tool-markdown', name: 'Markdown Formatter', kind: 'Tools', enabled: true, icon: 'code', summary: '文本格式化', detail: '文本处理工具的示例条目。开关不会执行脚本或启动进程。' },
    { id: 'tool-citation', name: 'Citation Helper', kind: 'Tools', enabled: false, icon: 'search', summary: '引用整理', detail: '引用整理工具的示例条目。此预览不会读取本机资料或调用外部 API。' },
  ]
}

export function initialLibrary(): LibraryItem[] {
  return [
    { id: 'library-product', title: 'Subergar 产品笔记', collection: '产品', kind: 'Markdown', body: '一个安静的能力工作区\n\n将资源、资料与记忆放在同一个本地工作区，让不同 Agent 可以使用一致的能力。\n\n资源库\n按 MCP、Skills、API 与 Tools 组织能力。启用选择与实际运行状态分开呈现，细节在需要时打开。\n\n资料与记忆\nLibrary 用于阅读和管理资料；Memory 用于保留需要跨任务使用的信息。两者拥有独立的生命周期。\n\n这是一份用于界面预览的示例资料，不来自本机知识库。' },
    { id: 'library-design', title: '界面设计原则', collection: '设计', kind: 'Markdown', body: '少一点打扰\n\n优先呈现名称、必要状态与主要操作。描述、配置和诊断在需要时展开。\n\n清楚的反馈\n启用一个示例开关后，立即反映当前选择。实际后台是否可用，由独立的只读健康检查说明。\n\n熟悉的桌面体验\n使用系统字体、舒适的列表间距与一致的键盘焦点。跟随系统明暗，也允许手动选择。' },
    { id: 'library-reading', title: '研究阅读清单', collection: '研究', kind: '文本', body: '阅读清单\n\n记录值得继续阅读的主题，整理问题与来源，再逐步形成笔记。\n\n· 本地能力管理的交互方式\n· 资料引用与可追溯性\n· 用户对长期记忆的控制\n\n此列表仅用于预览，不包含外部文件或真实个人资料。' },
  ]
}

export function initialMemories(): MemoryItem[] {
  return [
    { id: 'memory-communication', title: '沟通偏好', body: '默认使用中文交流。先给出结论，再补充必要的解释；技术内容尽量使用清楚、简短的表达。', scope: '个人', pinned: true },
    { id: 'memory-project', title: '项目工作方式', body: '开始新功能前先明确范围与验收条件。将实现、独立验证和审查分开，保留可复现的验证记录。', scope: 'Subergar', pinned: false },
    { id: 'memory-reading', title: '阅读习惯', body: '阅读资料时，先整理关键问题，再记录结论与出处。需要深入时保留原始来源以便回看。', scope: '个人', pinned: false },
  ]
}
