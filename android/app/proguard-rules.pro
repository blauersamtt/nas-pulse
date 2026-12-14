# Methoden, die die Weboberfläche über window.NPApp aufruft
-keepclassmembers class ch.naspulse.app.Bridge {
    @android.webkit.JavascriptInterface <methods>;
}
-keepattributes JavascriptInterface
