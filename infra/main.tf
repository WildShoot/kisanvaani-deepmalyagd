terraform {
  required_version = ">= 1.5.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

provider "aws" {
  region = var.aws_region
}

variable "aws_region" {
  type    = string
  default = "ap-south-1"
}

resource "aws_ecs_cluster" "kisan_vaani" {
  name = "kisan-vaani-cluster"
}

resource "aws_s3_bucket" "knowledge_docs" {
  bucket_prefix = "kisanvaani-knowledge-"
}

resource "aws_db_instance" "cooperative_db" {
  identifier                  = "kisanvaani-postgres"
  engine                      = "postgres"
  engine_version              = "15.4"
  instance_class              = "db.t4g.micro"
  allocated_storage           = 20
  db_name                     = "kisanvaani"
  username                    = "kvadmin"
  manage_master_user_password = true
  skip_final_snapshot         = true
}

resource "aws_ecs_task_definition" "orchestrator" {
  family                   = "kisanvaani-orchestrator"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = "512"
  memory                   = "1024"
  container_definitions = jsonencode([
    {
      name         = "orchestrator"
      image        = "kisanvaani/orchestrator:latest"
      essential    = true
      portMappings = [{ containerPort = 8000, hostPort = 8000 }]
    }
  ])
}

resource "aws_ecs_task_definition" "speech" {
  family                   = "kisanvaani-speech"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = "1024"
  memory                   = "2048"
  container_definitions = jsonencode([
    {
      name         = "speech"
      image        = "kisanvaani/speech:latest"
      essential    = true
      portMappings = [{ containerPort = 8001, hostPort = 8001 }]
    }
  ])
}

resource "aws_ecs_task_definition" "ingestion" {
  family                   = "kisanvaani-ingestion"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = "512"
  memory                   = "1024"
  container_definitions = jsonencode([
    {
      name      = "ingestion"
      image     = "kisanvaani/ingestion:latest"
      essential = true
    }
  ])
}

resource "aws_ecs_task_definition" "frontend" {
  family                   = "kisanvaani-frontend"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = "256"
  memory                   = "512"
  container_definitions = jsonencode([
    {
      name         = "frontend"
      image        = "kisanvaani/frontend:latest"
      essential    = true
      portMappings = [{ containerPort = 80, hostPort = 80 }]
    }
  ])
}

output "ecs_cluster_name" {
  value = aws_ecs_cluster.kisan_vaani.name
}

output "knowledge_bucket" {
  value = aws_s3_bucket.knowledge_docs.bucket
}