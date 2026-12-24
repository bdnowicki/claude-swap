# Finishes a claude.ai sign-in in the browser window the mailed link was opened
# in. See signin_page.py, which runs this and reads the one word it prints.
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$email = $env:CSWAP_SIGNIN_EMAIL
$origin = $env:CSWAP_SIGNIN_ORIGIN
$success = $env:CSWAP_SIGNIN_SUCCESS

$AE = [Windows.Automation.AutomationElement]
$Type = [Windows.Automation.ControlType]
$Any = [Windows.Automation.TreeScope]::Descendants

function New-Match($property, $value) {
    New-Object Windows.Automation.PropertyCondition($property, $value)
}

function Find-All($element, $type) {
    @($element.FindAll($Any, (New-Match $AE::ControlTypeProperty $type)))
}

function Find-Button($page, $name) {
    $found = @(Find-All $page $Type::Button | Where-Object { $_.Current.Name -eq $name -and $_.Current.IsEnabled })
    if ($found.Count -eq 1) { $found[0] }
}

# The page of the selected tab and its address.
function Get-ShownPage($window) {
    foreach ($page in (Find-All $window $Type::Document)) {
        if ($page.Current.IsOffscreen) { continue }
        $value = $null
        if ($page.TryGetCurrentPattern([Windows.Automation.ValuePattern]::Pattern, [ref]$value)) {
            return @{ Page = $page; Url = $value.Current.Value }
        }
    }
}

# The same, when it is on claude.ai; a page of any other site is never read
# further than its address.
function Get-SignInPage($window) {
    $at = Get-ShownPage $window
    if ($at -and $at.Url.StartsWith("$origin/")) {
        return @{ Page = $at.Page; Path = $at.Url.Substring($origin.Length) }
    }
}

# Whether the selected tab shows the page Claude Code sends the browser to once
# it has the sign-in.
function Test-Success($window) {
    $at = Get-ShownPage $window
    [bool]($at -and $at.Url.StartsWith($success))
}

function Select-Tab($tab) {
    $tab.GetCurrentPattern([Windows.Automation.SelectionItemPattern]::Pattern).Select()
}

function Close-Tab($tab) {
    $button = $tab.FindFirst($Any, (New-Match $AE::ControlTypeProperty $Type::Button))
    $button.GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern).Invoke()
}

# Calls $look until it returns something. The tree changes while it is read, so
# an element that is gone counts as not there yet.
function Wait-For([double]$seconds, [scriptblock]$look) {
    $until = [DateTime]::UtcNow.AddSeconds($seconds)
    do {
        try { $found = & $look } catch { $found = $null }
        if ($found) { return $found }
        Start-Sleep -Milliseconds 400
    } while ([DateTime]::UtcNow -lt $until)
}

function Stop-With($word) { [Console]::Out.WriteLine($word); exit 0 }

# 1. The window whose selected tab is the mailed link, and the code it shows.
$link = Wait-For 25 {
    $shown = @()
    foreach ($window in $AE::RootElement.FindAll([Windows.Automation.TreeScope]::Children, (New-Match $AE::ClassNameProperty 'Chrome_WidgetWin_1'))) {
        $at = Get-SignInPage $window
        if (-not $at -or -not $at.Path.StartsWith('/magic-link')) { continue }
        $codes = @(Find-All $at.Page $Type::Text | ForEach-Object { $_.Current.Name.Trim() } | Where-Object { $_ -match '^\d{6}$' })
        if ($codes.Count -eq 1) { $shown += @{ Window = $window; Code = $codes[0] } }
    }
    if ($shown.Count -eq 1) { $shown[0] }
}
if (-not $link) { Stop-With 'no-code' }
$window = $link.Window
$linkTab = Find-All $window $Type::TabItem | Where-Object {
    $_.GetCurrentPattern([Windows.Automation.SelectionItemPattern]::Pattern).Current.IsSelected
} | Select-Object -First 1

# 2. The tab of the same window that asks for the code.
$field = $null
foreach ($tab in (Find-All $window $Type::TabItem)) {
    Select-Tab $tab
    $field = Wait-For 2.5 {
        $at = Get-SignInPage $window
        if ($at) { $at.Page.FindFirst($Any, (New-Match $AE::AutomationIdProperty 'code')) }
    }
    if ($field) { break }
}
if (-not $field) { Stop-With 'no-field' }
$field.SetFocus()
$field.GetCurrentPattern([Windows.Automation.ValuePattern]::Pattern).SetValue($link.Code)
$verify = Wait-For 5 { Find-Button (Get-SignInPage $window).Page 'Verify email address' }
if (-not $verify) { Stop-With 'no-verify' }
$verify.GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern).Invoke()

# 3. The consent, for Claude Code and for the account that was asked for.
$consent = {
    $at = Get-SignInPage $window
    if (-not $at) { return }
    $texts = @(Find-All $at.Page $Type::Text | ForEach-Object { $_.Current.Name.Trim() })
    if (($texts -contains $email) -and ($texts -match '^Claude Code would like to connect')) {
        Find-Button $at.Page 'Authorize'
    }
}
$button = Wait-For 25 { if (Test-Success $window) { 'approved' } else { & $consent } }
if (-not $button) { Stop-With 'no-consent' }
$approved = $button -is [string]
for ($attempt = 1; -not $approved; $attempt++) {
    if ($attempt -gt 3) { Stop-With 'not-authorized' }
    # The browser can answer an error and still act on the click, so what
    # counts is whether the page goes away.
    try { $button.GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern).Invoke() } catch { }
    $approved = Wait-For 6 { -not (& $consent) }
}

# 4. The two tabs of this sign-in, and with them the window when it has no
# others. Not before the success page: until then the browser may still be on
# its way back to Claude Code.
if (-not (Wait-For 45 { Test-Success $window })) { Stop-With 'left-open' }
$handle = $window.Current.NativeWindowHandle
try {
    Select-Tab $linkTab
    if (Wait-For 3 { $at = Get-SignInPage $window; $at -and $at.Path.StartsWith('/magic-link') }) {
        Close-Tab $linkTab
    }
    Select-Tab $tab
    if (Wait-For 3 { Test-Success $window }) { Close-Tab $tab }
} catch { }
$closed = Wait-For 4 {
    -not $AE::RootElement.FindFirst([Windows.Automation.TreeScope]::Children, (New-Match $AE::NativeWindowHandleProperty $handle))
}
if ($closed) { Stop-With 'done' }
Stop-With 'left-open'
