import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

// The release signing key lives outside the repository. Point EXPENSE_NOTIFIER_SIGNING at a
// properties file with storeFile, storePassword, keyAlias and keyPassword to build a signed release.
val signingProps: Properties? = System.getenv("EXPENSE_NOTIFIER_SIGNING")
    ?.let { file(it) }
    ?.takeIf { it.exists() }
    ?.let { source -> Properties().apply { source.inputStream().use { load(it) } } }

// Optional test build against another server, installed next to the real app:
//   gradlew assembleRelease -PserverUrl=https://host:8443 -PappIdSuffix=.desktop -PappLabel="Expense (desktop)"
val serverUrl = (findProperty("serverUrl") as String?) ?: "https://thyme.example.ts.net"
val appIdSuffix = (findProperty("appIdSuffix") as String?) ?: ""
val appLabel = (findProperty("appLabel") as String?) ?: "Expense Notifier"

android {
    namespace = "app.expense.notifier"
    compileSdk = 35

    defaultConfig {
        applicationId = "app.expense.notifier"
        minSdk = 26
        targetSdk = 35
        versionCode = 6
        versionName = "1.5"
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

    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20240303")
}
