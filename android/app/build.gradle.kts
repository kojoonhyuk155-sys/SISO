plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "com.syncore.siso"
    compileSdk = 35
    buildToolsVersion = "35.0.0"

    defaultConfig {
        applicationId = "com.syncore.siso"
        minSdk = 26
        targetSdk = 35
        // 버전은 gradle.properties 의 sisoVersionCode·sisoVersionName 한 곳에서 바꾼다(APK 파일 이름에도 쓰임).
        versionCode = property("sisoVersionCode").toString().toInt()
        versionName = property("sisoVersionName").toString()
    }

    buildFeatures { buildConfig = true }

    flavorDimensions += "role"
    productFlavors {
        create("customer") {
            dimension = "role"
            applicationIdSuffix = ".customer"
            resValue("string", "app_name", "SISO")
            resValue("color", "icon_bg", "#FFFFFF")
            buildConfigField("String", "ROLE", "\"customer\"")
            manifestPlaceholders["scheme"] = "siso-customer"
            buildConfigField("String", "START_PATH", "\"/customer\"")
            buildConfigField("String", "FALLBACK_PATH", "\"/\"")
            buildConfigField("boolean", "KIOSK", "false")
            manifestPlaceholders["orientation"] = "portrait"
        }
        create("owner") {
            dimension = "role"
            applicationIdSuffix = ".owner"
            resValue("string", "app_name", "SISO 사장님")
            resValue("color", "icon_bg", "#F26918")
            buildConfigField("String", "ROLE", "\"owner\"")
            manifestPlaceholders["scheme"] = "siso-owner"
            buildConfigField("String", "START_PATH", "\"/owner\"")
            buildConfigField("String", "FALLBACK_PATH", "\"/owner\"")
            buildConfigField("boolean", "KIOSK", "false")
            manifestPlaceholders["orientation"] = "unspecified"
        }
        create("counter") {
            dimension = "role"
            applicationIdSuffix = ".counter"
            resValue("string", "app_name", "SISO 카운터")
            resValue("color", "icon_bg", "#072048")
            buildConfigField("String", "ROLE", "\"counter\"")
            manifestPlaceholders["scheme"] = "siso-counter"
            buildConfigField("String", "START_PATH", "\"/counter\"")
            buildConfigField("String", "FALLBACK_PATH", "\"/owner/counter\"")
            buildConfigField("boolean", "KIOSK", "true")
            manifestPlaceholders["orientation"] = "sensorLandscape"
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }

    lint {
        abortOnError = false
        checkReleaseBuilds = false
    }
}

dependencies {
    implementation("androidx.core:core-ktx:1.16.0")
}