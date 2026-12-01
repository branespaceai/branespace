"""Read three setup facts from the genuine Edge window, without taking or activating a control."""
from contextlib import contextmanager
import queue
import subprocess
import threading


STEPS=("review_visible","finish_enabled","dismissed_and_shell_visible")
QUERY=r"""
    $ErrorActionPreference='Stop'
    Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
    $kind=[Windows.Automation.ControlType]::Button
    $scope=[Windows.Automation.TreeScope]::Descendants
    function visible($root,$name,$button,$enabled) {
      $condition=[Windows.Automation.PropertyCondition]::new([Windows.Automation.AutomationElement]::NameProperty,$name)
      if($button){
        $control=[Windows.Automation.PropertyCondition]::new([Windows.Automation.AutomationElement]::ControlTypeProperty,$kind)
        $condition=[Windows.Automation.AndCondition]::new($condition,$control)
      }
      $found=$root.FindFirst($scope,$condition)
      if($null -eq $found){return $false}
      return (-not $found.Current.IsOffscreen) -and ((-not $enabled) -or $found.Current.IsEnabled)
    }
    $until=[DateTime]::UtcNow.AddMinutes(14)
    $review=$false
    $finish=$false
    $gone=$null
    $seenWindow=[IntPtr]::Zero
    $candidatePaths=@(
      (Join-Path ([Environment]::GetFolderPath('ProgramFilesX86')) 'Microsoft\Edge\Application\msedge.exe'),
      (Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'Microsoft\Edge\Application\msedge.exe')
    )
    while([DateTime]::UtcNow -lt $until){
      try{
        $edges=@(Get-Process -Name msedge -ErrorAction SilentlyContinue | Where-Object {
          $_.MainWindowHandle -ne [IntPtr]::Zero -and $candidatePaths -contains $_.Path -and
          $_.MainWindowTitle -match '^branespace\.ai(?:\s+[-\u2013\u2014].*)?$'
        })
        if($edges.Count -eq 1 -and ($seenWindow -eq [IntPtr]::Zero -or $edges[0].MainWindowHandle -eq $seenWindow)){
          $root=[Windows.Automation.AutomationElement]::FromHandle($edges[0].MainWindowHandle)
          $inReview=visible $root 'Review permissions' $false $false
          if($inReview -and -not $review){
            $seenWindow=$edges[0].MainWindowHandle;$review=$true
            [Console]::WriteLine('review_visible');[Console]::Out.Flush()
          }
          if($review){
            $enabled=visible $root 'Finish setup' $true $true
            if($enabled -and -not $finish){
              $finish=$true;[Console]::WriteLine('finish_enabled');[Console]::Out.Flush()
            }
            if($finish -and (-not $inReview) -and (visible $root 'Send message' $true $false)){
              if($null -eq $gone){$gone=[DateTime]::UtcNow}
              if(([DateTime]::UtcNow-$gone).TotalSeconds -ge 2.1){
                [Console]::WriteLine('dismissed_and_shell_visible');[Console]::Out.Flush();break
              }
            }else{$gone=$null}
          }
        }else{$gone=$null}
      }catch{$gone=$null}
      Start-Sleep -Milliseconds 550
    }
"""


class VisibleSteps:
    def __init__(self):
        self.count=0
        self.pending=queue.SimpleQueue()

    def collect(self,lines):
        for line in lines:
            if line in (b"review_visible\r\n",b"finish_enabled\r\n",b"dismissed_and_shell_visible\r\n",
                        b"review_visible\n",b"finish_enabled\n",b"dismissed_and_shell_visible\n"):
                self.pending.put(line.strip().decode("ascii"))

    def read(self):
        while True:
            try:step=self.pending.get_nowait()
            except queue.Empty:break
            if self.count<len(STEPS) and step==STEPS[self.count]:
                self.count+=1
        return {name:i<self.count for i,name in enumerate(STEPS)}


@contextmanager
def watch(powershell):
    observed=VisibleSteps()
    proc=subprocess.Popen([str(powershell),"-NoProfile","-NonInteractive","-Command",QUERY],
                          stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                          creationflags=subprocess.CREATE_NO_WINDOW)
    reader=threading.Thread(target=observed.collect,args=(proc.stdout,),daemon=True)
    reader.start()
    try:yield observed
    finally:
        if proc.poll() is None:
            proc.terminate()
        try:proc.wait(4)
        except subprocess.TimeoutExpired:
            proc.kill();proc.wait(4)
        reader.join(4);proc.stdout.close()
