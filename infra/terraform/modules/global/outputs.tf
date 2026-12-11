output "candidate_region_index_table" {
  value = aws_dynamodb_table.candidate_region_index.name
}

output "hostnames" {
  value = {
    candidate = "candidate.${var.domain}"
    console   = "console.${var.domain}"
    api       = "api.${var.domain}"
    join      = { for r in keys(var.cells) : r => "${r}.join.${var.domain}" }
    livekit   = { for r in keys(var.cells) : r => "${r}.livekit.${var.domain}" }
  }
}
