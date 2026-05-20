# meta 项目

本项目用于集中管理基础设施（IaC）和 CI/CD 流程。

## 目录结构
- tf/                # 存放 Terraform 资源定义
- env/               # 各环境变量文件
- version.txt        # 当前部署版本
- cicd/              # CI/CD 流程配置（如 GitHub Actions、Azure DevOps）

## 使用说明
- 仅在资源变更时运行 tf 目录下的 Terraform 脚本
- build/deploy 时自动更新 dev 环境，成功后自动推进 qa，prod 需手动审批
