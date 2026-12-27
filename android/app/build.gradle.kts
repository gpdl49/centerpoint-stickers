plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

// Public client settings from a Gradle property or an environment variable. Any empty value turns sign-in off.
fun oidcSetting(name: String, format: Regex): String {
    val value = providers.gradleProperty(name).orElse(providers.environmentVariable(name)).orElse("").get().trim()
    require(value.isEmpty() || format.matches(value)) { "$name has an invalid value." }
    return value
}

val oidcSettings = mapOf(
    "STICKERS_OIDC_ISSUER" to Regex("https://[A-Za-z0-9.-]+(:[0-9]+)?(/[A-Za-z0-9._~-]+)*"),
    "STICKERS_OIDC_CLIENT_ID" to Regex("[A-Za-z0-9@._-]+"),
    "STICKERS_OIDC_PROJECT_ID" to Regex("[A-Za-z0-9_-]+"),
).mapValues { (name, format) -> oidcSetting(name, format) }

if (oidcSettings.values.any { it.isEmpty() } && oidcSettings.values.any { it.isNotEmpty() }) {
    logger.warn("Submission sign-in is off. Missing: ${oidcSettings.filterValues { it.isEmpty() }.keys.joinToString()}")
}

android {
    namespace = "xyz.vidur.stickers"
    compileSdk = 36

    defaultConfig {
        applicationId = "xyz.vidur.stickers"
        minSdk = 28
        targetSdk = 36
        versionCode = 1
        versionName = "0.1.0"
        manifestPlaceholders["appAuthRedirectScheme"] = "xyz.vidur.stickers.android"
        oidcSettings.forEach { (name, value) -> buildConfigField("String", name, "\"$value\"") }
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }

    buildFeatures { buildConfig = true }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    lint {
        warningsAsErrors = false
        // AppAuth depends on AppCompat, but this app's own screens use framework views and themes.
        disable += "AppCompatCustomView"
    }
}

kotlin {
    jvmToolchain(17)
}

dependencies {
    implementation("net.openid:appauth:0.11.1")
    testImplementation("junit:junit:4.13.2")
    testImplementation("com.squareup.okhttp3:mockwebserver:4.12.0")
    testImplementation("org.json:json:20240303")
    androidTestImplementation("androidx.test.ext:junit:1.2.1")
    androidTestImplementation("androidx.test:runner:1.6.2")
    androidTestImplementation("com.squareup.okhttp3:mockwebserver:4.12.0")
    androidTestImplementation("com.squareup.okhttp3:okhttp-tls:4.12.0")
}
