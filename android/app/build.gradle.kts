import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}

// The release signing key lives outside the repository. Point EXPENSE_NOTIFIER_SIGNING at a
// properties file with storeFile, storePassword, keyAlias and keyPassword to build a signed release.
val signingProps: Properties? = System.getenv("EXPENSE_NOTIFIER_SIGNING")
    ?.let { file(it) }
    ?.takeIf { it.exists() }
    ?.let { source -> Properties().apply { source.inputStream().use { load(it) } } }

// Optional test build against another server, installed next to the real app:
//   gradlew assembleRelease -PserverUrl=https://host:8443 -PappIdSuffix=.desktop -PappLabel="Expense (desktop)"
// The real address is not in the repo: put serverUrl=https://... in ~/.gradle/gradle.properties.
val serverUrl = (findProperty("serverUrl") as String?) ?: "https://tracker.example.ts.net"
val appIdSuffix = (findProperty("appIdSuffix") as String?) ?: ""
val appLabel = (findProperty("appLabel") as String?) ?: "Expense Notifier"

android {
    namespace = "app.expense.notifier"
    compileSdk = 35

    defaultConfig {
        applicationId = "app.expense.notifier"
        minSdk = 26
        targetSdk = 35
        versionCode = 39
        versionName = "1.38"
        if (appIdSuffix.isNotEmpty()) applicationIdSuffix = appIdSuffix
        manifestPlaceholders["appLabel"] = appLabel
    }

    signingConfigs {
        if (signingProps != null) {
            create("release") {
                storeFile = file(signingProps.getProperty("storeFile"))
                storePassword = signingProps.getProperty("storePassword")
                keyAlias = signingProps.getProperty("keyAlias")
                keyPassword = signingProps.getProperty("keyPassword")
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            signingConfig = signingConfigs.findByName("release")
            buildConfigField("String", "SERVER_URL", "\"$serverUrl\"")
        }
        debug {
            // The emulator reaches a test server on this PC at 10.0.2.2 (debug builds allow plain http).
            buildConfigField("String", "SERVER_URL", "\"http://10.0.2.2:8792\"")
        }
    }

    buildFeatures {
        buildConfig = true
        compose = true
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }

    testOptions {
        unitTests.isReturnDefaultValues = true
    }
}

dependencies {
    implementation("androidx.work:work-runtime-ktx:2.9.1")

    // Native screens: Jetpack Compose with Material 3. JSON stays on the built-in org.json, HTTP on Session.kt.
    implementation(platform("androidx.compose:compose-bom:2024.10.01"))
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.activity:activity-compose:1.9.3")
    implementation("androidx.navigation:navigation-compose:2.8.4")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.8.7")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.8.7")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.9.0")
    // Home-screen widget, written like the Compose screens.
    implementation("androidx.glance:glance-appwidget:1.1.1")
    debugImplementation("androidx.compose.ui:ui-tooling")

    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20240303")
}
