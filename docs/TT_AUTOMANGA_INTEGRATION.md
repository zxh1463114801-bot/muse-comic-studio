# TT AutoManga 集成说明

主工作台通过本地 HTTP 接口对接 TT AutoManga，用于进一步排版、编辑气泡和导出漫画。

- 上游仓库：`https://github.com/TTDiang2/TT_AutoManga`
- 固定提交：`3ad631803871016e5b6c5c3c69dd59f9491f521a`
- 上游许可：MIT；安装时保留上游 LICENSE。
- 安装位置：`vendor/TT_AutoManga/`
- Python 环境：`vendor/TT_AutoManga/.venv312/`
- 默认地址：`http://127.0.0.1:5180`

项目源码不包含第三方工作目录。`install.ps1` 会克隆上游、检出固定提交、安装后端依赖、应用本项目的小型兼容补丁并构建前端。

`tools/patch_vendor.py` 包含可重复执行的补丁：

1. 为上游错误处理分支补充 `logging` 导入。
2. 在前端读取工作台传入的 `project` 参数，打开指定漫画作品。
3. 支持通过 `lang=zh` 打开中文界面。

补丁修改前会在本机 `vendor/` 下保留原文件。上游安装目录、构建产物、日志和运行数据不提交到本项目仓库。

`studio/automanga.py` 负责创建或更新项目、上传图片、同步页面几何，并返回可打开的本地项目地址。重复导入时更新本工作台管理的内容，保留人工添加的页面和画格。

主工作台与 TT 共用 `studio/layout.py` 提供的页面布局与阅读顺序。TT 保留上传原图颜色；黑白转换以主工作台本地导出为准。自动定位漫画气泡尚未实现，可在 TT 中继续编辑。

安装脚本未安装 GPU 推理模型。使用额外的推理或放大功能前，需要另行配置相应依赖。
