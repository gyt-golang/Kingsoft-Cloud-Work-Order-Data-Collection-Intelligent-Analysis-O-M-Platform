# 金山云基础设施配置（Terraform / ksyun provider）
# 对齐项目经历：基于金山云 KEC 云服务器规划管理节点与推理节点双节点架构，
# 配置安全组规则、弹性公网 IP 与网络 ACL，完成星流平台 API 密钥申请与 IAM 权限管控。
#
# 内外网隔离架构：
#   - 管理节点（manage）部署于内网管理子网，承载工单采集/脱敏/同步；
#   - 推理节点（inference）部署于推理子网，仅放行星流平台 API 出向；
#   - 网络 ACL 在子网边界做入向/出向隔离，安全组在实例边界做端口级管控。

terraform {
  required_providers {
    ksyun = {
      source  = "kingsoftcloud/ksyun"
      version = "~> 1.0"
    }
  }
}

variable "region" { default = "cn-beijing-6" }
variable "availability_zone" { default = "cn-beijing-6a" }
variable "image_id" { default = "img-xxxxx" }   # 预装 Docker 的 KEC 镜像
variable "instance_type_manage" { default = "N3.2B" }
variable "instance_type_inference" { default = "I3.4B" }  # 推理节点需更高配 CPU/内存

# ---------- 专有网络（VPC）与双子网 ----------
resource "ksyun_vpc" "starflow" {
  vpc_name   = "starflow-vpc"
  cidr_block = "10.0.0.0/16"
}

resource "ksyun_subnet" "manage" {
  vpc_id     = ksyun_vpc.starflow.id
  cidr_block = "10.0.1.0/24"
  subnet_name = "starflow-manage-subnet"
  zone_id    = var.availability_zone
}

resource "ksyun_subnet" "inference" {
  vpc_id     = ksyun_vpc.starflow.id
  cidr_block = "10.0.2.0/24"
  subnet_name = "starflow-inference-subnet"
  zone_id    = var.availability_zone
}

# ---------- 网络 ACL（子网边界隔离）----------
resource "ksyun_acl" "starflow" {
  acl_name = "starflow-acl"
}

# 管理子网：仅允许内网访问工单采集端口，出向放行工单系统 API
# 推理子网：入向仅放行管理节点 9100，出向仅放行星流平台 API
# （具体 ingress/egress 规则按生产安全基线填写，此处给出结构）

# ---------- 安全组（实例边界端口级管控）----------
resource "ksyun_security_group" "manage" {
  vpc_id = ksyun_vpc.starflow.id
  name   = "starflow-manage-sg"
}

resource "ksyun_security_group_rule" "manage_health" {
  security_group_id = ksyun_security_group.manage.id
  protocol          = "tcp"
  port              = "9101"
  direction         = "in"
  cidr_block        = "10.0.0.0/16"   # 仅内网可探活
  policy            = "allow"
}

resource "ksyun_security_group" "inference" {
  vpc_id = ksyun_vpc.starflow.id
  name   = "starflow-inference-sg"
}

resource "ksyun_security_group_rule" "inference_api" {
  security_group_id = ksyun_security_group.inference.id
  protocol          = "tcp"
  port              = "9100"
  direction         = "in"
  cidr_block        = "10.0.1.0/24"   # 仅管理子网可调用推理服务
  policy            = "allow"
}

resource "ksyun_security_group_rule" "inference_egress_starflow" {
  security_group_id = ksyun_security_group.inference.id
  protocol          = "tcp"
  port              = "443"
  direction         = "out"
  cidr_block        = "0.0.0.0/0"     # 出向放行星流平台 API（生产应收敛到星流平台 IP 段）
  policy            = "allow"
}

# ---------- 弹性公网 IP（仅管理节点出向访问工单系统 API）----------
resource "ksyun_eip" "manage" {
  band_width    = 5
  internet_line = "BGP"
  name          = "starflow-manage-eip"
}

resource "ksyun_eip_associate" "manage" {
  allocation_id = ksyun_eip.manage.id
  instance_id   = ksyun_instance.manage.id
  instance_type = "Ipc"
}

# ---------- KEC 双节点实例 ----------
resource "ksyun_instance" "manage" {
  instance_type   = var.instance_type_manage
  image_id        = var.image_id
  subnet_id       = ksyun_subnet.manage.id
  security_group_id = ksyun_security_group.manage.id
  instance_name   = "starflow-manage"
  availability_zone = var.availability_zone
}

resource "ksyun_instance" "inference" {
  instance_type   = var.instance_type_inference
  image_id        = var.image_id
  subnet_id       = ksyun_subnet.inference.id
  security_group_id = ksyun_security_group.inference.id
  instance_name   = "starflow-inference"
  availability_zone = var.availability_zone
}

# ---------- 输出 ----------
output "manage_instance_id" { value = ksyun_instance.manage.id }
output "inference_instance_id" { value = ksyun_instance.inference.id }
output "manage_eip" { value = ksyun_eip.manage.public_ip }
