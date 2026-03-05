$ErrorActionPreference = "Continue"
$Profile = "personal"

function Invoke-AwsJson {
  param([string]$Command)
  try {
    $raw = Invoke-Expression "$Command 2>`$null"
    if (-not $raw) { return $null }
    $text = ($raw | Out-String).Trim()
    if (-not $text) { return $null }
    return ($text | ConvertFrom-Json)
  } catch {
    return $null
  }
}

Write-Host "Getting enabled regions..."
$regionsText = (aws ec2 describe-regions --all-regions --profile $Profile --query "Regions[?OptInStatus=='opt-in-not-required' || OptInStatus=='opted-in'].RegionName" --output text | Out-String).Trim()
if (-not $regionsText) {
  Write-Host "No regions found. Check AWS profile/credentials."
  exit 1
}
$Regions = $regionsText -split "\s+" | Where-Object { $_ }

foreach ($Region in $Regions) {
  Write-Host "=== Region: $Region ==="

  try { aws sts get-caller-identity --region $Region --profile $Profile | Out-Null } catch { continue }

  $stacksObj = Invoke-AwsJson "aws cloudformation list-stacks --region $Region --profile $Profile --stack-status-filter CREATE_COMPLETE UPDATE_COMPLETE UPDATE_ROLLBACK_COMPLETE ROLLBACK_COMPLETE IMPORT_COMPLETE IMPORT_ROLLBACK_COMPLETE --output json"
  if ($stacksObj -and $stacksObj.StackSummaries) {
    $stackNames = $stacksObj.StackSummaries | Where-Object { $_.StackName -notlike 'StackSet-*' } | Select-Object -ExpandProperty StackName
    foreach ($name in $stackNames) {
      if ($name) {
        Write-Host "Deleting stack: $name"
        aws cloudformation delete-stack --stack-name $name --region $Region --profile $Profile | Out-Null
      }
    }
  }

  $fnObj = Invoke-AwsJson "aws lambda list-functions --region $Region --profile $Profile --output json"
  if ($fnObj -and $fnObj.Functions) {
    foreach ($f in $fnObj.Functions) {
      if ($f.FunctionName) {
        Write-Host "Deleting lambda: $($f.FunctionName)"
        aws lambda delete-function --function-name $f.FunctionName --region $Region --profile $Profile | Out-Null
      }
    }
  }

  $qObj = Invoke-AwsJson "aws sqs list-queues --region $Region --profile $Profile --output json"
  if ($qObj -and $qObj.QueueUrls) {
    foreach ($q in $qObj.QueueUrls) {
      if ($q) {
        Write-Host "Deleting queue: $q"
        aws sqs delete-queue --queue-url $q --region $Region --profile $Profile | Out-Null
      }
    }
  }

  $lgObj = Invoke-AwsJson "aws logs describe-log-groups --region $Region --profile $Profile --output json"
  if ($lgObj -and $lgObj.logGroups) {
    foreach ($lg in $lgObj.logGroups) {
      if ($lg.logGroupName) {
        Write-Host "Deleting log group: $($lg.logGroupName)"
        aws logs delete-log-group --log-group-name $lg.logGroupName --region $Region --profile $Profile | Out-Null
      }
    }
  }

  $dbObj = Invoke-AwsJson "aws glue get-databases --region $Region --profile $Profile --output json"
  if ($dbObj -and $dbObj.DatabaseList) {
    foreach ($db in $dbObj.DatabaseList) {
      if ($db.Name -and $db.Name -ne "default") {
        $tablesObj = Invoke-AwsJson "aws glue get-tables --database-name $($db.Name) --region $Region --profile $Profile --output json"
        if ($tablesObj -and $tablesObj.TableList) {
          foreach ($t in $tablesObj.TableList) {
            if ($t.Name) {
              Write-Host "Deleting Glue table: $($db.Name).$($t.Name)"
              aws glue delete-table --database-name $db.Name --name $t.Name --region $Region --profile $Profile | Out-Null
            }
          }
        }
        Write-Host "Deleting Glue database: $($db.Name)"
        aws glue delete-database --name $db.Name --region $Region --profile $Profile | Out-Null
      }
    }
  }

  $wgObj = Invoke-AwsJson "aws athena list-work-groups --region $Region --profile $Profile --output json"
  if ($wgObj -and $wgObj.WorkGroups) {
    foreach ($wg in $wgObj.WorkGroups) {
      if ($wg.Name -and $wg.Name -ne "primary") {
        Write-Host "Deleting Athena workgroup: $($wg.Name)"
        aws athena delete-work-group --work-group $wg.Name --recursive-delete-option --region $Region --profile $Profile | Out-Null
      }
    }
  }
}

Write-Host "=== Global S3 cleanup ==="
$bucketsObj = Invoke-AwsJson "aws s3api list-buckets --profile $Profile --output json"
if ($bucketsObj -and $bucketsObj.Buckets) {
  foreach ($b in $bucketsObj.Buckets) {
    $name = $b.Name
    if (-not $name) { continue }
    Write-Host "Emptying bucket: $name"
    try { aws s3 rm "s3://$name" --recursive --profile $Profile | Out-Null } catch {}
    Write-Host "Deleting bucket: $name"
    try { aws s3api delete-bucket --bucket $name --profile $Profile | Out-Null } catch {}
  }
}

Write-Host "=== Waiting for CloudFormation deletes ==="
foreach ($Region in $Regions) {
  $inProgress = Invoke-AwsJson "aws cloudformation list-stacks --region $Region --profile $Profile --stack-status-filter DELETE_IN_PROGRESS --output json"
  if ($inProgress -and $inProgress.StackSummaries) {
    foreach ($s in $inProgress.StackSummaries) {
      if ($s.StackName) {
        Write-Host "Waiting: $($s.StackName) ($Region)"
        try { aws cloudformation wait stack-delete-complete --stack-name $s.StackName --region $Region --profile $Profile } catch {}
      }
    }
  }
}

Write-Host "Reset run complete."
